"""会话工作区 → 一次性 CodeRunner 沙箱的有界文件快照。"""

from __future__ import annotations

import os
import stat
from pathlib import Path

DEFAULT_SEED_MAX_FILES = 200
DEFAULT_SEED_MAX_FILE_BYTES = 10 * 1024 * 1024
DEFAULT_SEED_MAX_TOTAL_BYTES = 30 * 1024 * 1024

_SKIP_DIR_NAMES = frozenset({"__pycache__", "node_modules"})
_RESERVED_ROOTS = ("inputs", "outputs")


def is_reserved_sandbox_path(rel_path: str) -> bool:
    """路径是否落在沙箱保留目录（任务输入 / 最终输出）内。"""
    clean = rel_path.replace("\\", "/").strip()
    while clean.startswith("./"):
        clean = clean[2:]
    clean = clean.lstrip("/")
    if not clean:
        return False
    first = clean.split("/", 1)[0].casefold()
    return first in _RESERVED_ROOTS


def collect_workspace_files(
    workspace: Path,
    *,
    max_files: int = DEFAULT_SEED_MAX_FILES,
    max_file_bytes: int = DEFAULT_SEED_MAX_FILE_BYTES,
    max_total_bytes: int = DEFAULT_SEED_MAX_TOTAL_BYTES,
) -> dict[str, bytes]:
    """复制可见普通文件的快照；限制数量/体积，跳过隐藏、缓存、保留目录与符号链接。"""
    if max_files < 1 or max_file_bytes < 1 or max_total_bytes < 1:
        return {}
    root = workspace.resolve()
    if not root.is_dir():
        return {}
    files: dict[str, bytes] = {}
    total = 0
    for dirpath, dirnames, filenames in os.walk(root, topdown=True, followlinks=False):
        current = Path(dirpath)
        dirnames[:] = sorted(
            name
            for name in dirnames
            if not name.startswith(".")
            and name not in _SKIP_DIR_NAMES
            and name not in _RESERVED_ROOTS
            and not (current / name).is_symlink()
        )
        for name in sorted(filenames):
            if len(files) >= max_files:
                return files
            data = _read_candidate(current / name, root, max_file_bytes, max_total_bytes - total)
            if data is None:
                continue
            rel_path, raw = data
            files[rel_path] = raw
            total += len(raw)
    return files


def _read_candidate(path: Path, root: Path, max_file_bytes: int, remaining_bytes: int) -> tuple[str, bytes] | None:
    try:
        if path.name.startswith(".") or path.is_symlink():
            return None
        resolved = path.resolve(strict=True)
        if root not in resolved.parents:
            return None
        rel_path = path.relative_to(root).as_posix()
        if is_reserved_sandbox_path(rel_path):
            return None
        info = resolved.stat()
        if not stat.S_ISREG(info.st_mode):
            return None
        if info.st_size > max_file_bytes or info.st_size > remaining_bytes:
            return None
        raw = path.read_bytes()
    except OSError:
        return None
    if len(raw) > max_file_bytes or len(raw) > remaining_bytes:
        return None
    return rel_path, raw
