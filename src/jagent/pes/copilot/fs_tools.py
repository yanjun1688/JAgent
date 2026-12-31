"""受控工作区文件读写工具（Fail-Closed 路径逃逸与敏感文件防护）。"""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Any

from .spec import ToolSpec, require_str

_SKIP_DIRS = frozenset({".git", "node_modules", ".venv", "__pycache__"})
_MAX_READ_BYTES = 32 * 1024
_MAX_WRITE_BYTES = 256 * 1024
_MAX_LIST_ITEMS = 100


def resolve_safe_path(workspace: Path, raw_path: str) -> Path:
    """解析并校验工作区相对路径，严禁逃逸工作区或访问 .git / .env。"""
    root = workspace.resolve()
    rel = (raw_path or "").strip()
    target = (root / rel).resolve() if rel else root
    if not target.is_relative_to(root):
        raise ValueError(f"禁止访问工作区外路径: {raw_path}")
    for part in target.relative_to(root).parts:
        if part == ".git" or part == ".env" or part.startswith(".env."):
            raise ValueError(f"禁止访问敏感路径: {part}")
    return target


def _fs_list(workspace: Path, args: Mapping[str, Any]) -> dict[str, Any]:
    target = resolve_safe_path(workspace, str(args.get("path") or ""))
    if not target.is_dir():
        raise ValueError(f"目录不存在: {target.name}")
    root = workspace.resolve()
    entries: list[dict[str, Any]] = []
    for child in sorted(target.iterdir(), key=lambda p: (not p.is_dir(), p.name.lower())):
        if child.name in _SKIP_DIRS or child.name == ".env" or child.name.startswith(".env."):
            continue
        entries.append(
            {
                "name": child.name,
                "path": str(child.relative_to(root)).replace("\\", "/"),
                "type": "dir" if child.is_dir() else "file",
                "size": 0 if child.is_dir() else child.stat().st_size,
            }
        )
        if len(entries) >= _MAX_LIST_ITEMS:
            break
    return {"path": str(target.relative_to(root)).replace("\\", "/") or ".", "entries": entries, "count": len(entries)}


def _fs_read(workspace: Path, args: Mapping[str, Any]) -> dict[str, Any]:
    target = resolve_safe_path(workspace, require_str(args, "path"))
    if not target.is_file():
        raise ValueError(f"文件不存在: {target.name}")
    raw = target.read_bytes()[: _MAX_READ_BYTES + 1]
    truncated = len(raw) > _MAX_READ_BYTES
    text = raw[:_MAX_READ_BYTES].decode("utf-8", errors="replace")
    lines = text.splitlines()
    start_line = max(1, int(args.get("start_line") or 1))
    end_line = min(len(lines), int(args.get("end_line") or min(len(lines), start_line + 199)))
    sliced = "\n".join(lines[start_line - 1 : end_line]) if lines and start_line <= len(lines) else ""
    return {
        "path": str(target.relative_to(workspace.resolve())).replace("\\", "/"),
        "start_line": start_line,
        "end_line": end_line,
        "total_lines": len(lines),
        "truncated": truncated,
        "content": sliced,
    }


def _fs_write(workspace: Path, args: Mapping[str, Any]) -> dict[str, Any]:
    target = resolve_safe_path(workspace, require_str(args, "path"))
    content = str(args.get("content") if args.get("content") is not None else "")
    encoded = content.encode("utf-8")
    if len(encoded) > _MAX_WRITE_BYTES:
        raise ValueError(f"写入内容超过 {_MAX_WRITE_BYTES} 字节上限")
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(encoded)
    return {
        "path": str(target.relative_to(workspace.resolve())).replace("\\", "/"),
        "bytes_written": len(encoded),
    }


def _verify_fs_write(workspace: Path, args: Mapping[str, Any], data: Any) -> tuple[bool, str]:
    """写后读回校验：确认目标文件真实落盘且字节数与写入一致。"""
    target = resolve_safe_path(workspace, require_str(args, "path"))
    if not target.is_file():
        return False, f"文件写入后未在磁盘找到: {target.name}"
    expected = int(data.get("bytes_written") or 0) if isinstance(data, Mapping) else 0
    actual = len(target.read_bytes())
    if actual != expected:
        return False, f"读回字节数不一致: expected={expected}, actual={actual}"
    return True, f"已读回校验落盘 {actual} 字节"


def register_fs_tools(registry: Any, workspace: Path) -> None:
    """向 Copilot 注册受控工作区文件读写工具。"""
    specs = [
        ToolSpec(
            name="fs_list",
            category="filesystem",
            description="列出工作区指定目录下的文件和子目录（自动跳过 .git / .venv / node_modules）。",
            parameters={"path": "可选相对目录路径，默认为工作区根目录"},
            is_write=False,
            handler=lambda a: _fs_list(workspace, a),
        ),
        ToolSpec(
            name="fs_read",
            category="filesystem",
            description="按行读取工作区内的文本文件内容（最多 32KB / 200 行）。",
            parameters={"path": "相对文件路径", "start_line": "可选起始行号", "end_line": "可选结束行号"},
            is_write=False,
            handler=lambda a: _fs_read(workspace, a),
        ),
        ToolSpec(
            name="fs_write",
            category="filesystem",
            description="向工作区内指定相对路径写入文本文件（禁止覆盖 .git 或 .env）。",
            parameters={"path": "相对文件路径", "content": "完整文本内容"},
            is_write=True,
            handler=lambda a: _fs_write(workspace, a),
            post_verify=lambda a, d: _verify_fs_write(workspace, a, d),
        ),
    ]
    for spec in specs:
        registry.register(spec)
