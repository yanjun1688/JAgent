"""判定标准 = 文档（LLM 判定）。

用户不写机器断言。他写一段人话文档（markdown），说明"什么算对"；
执行完成后由 LLM 结合执行证据判断：符合 / 不符合 / 判不了，并引用文档里的哪一句。

边界：
* 本模块只管文档的读写（数据根 ``standards_docs/<name>.md``）；
* 判定在 ``jagent/assessment.py``，是产品层的评估，不是 kernel 的验证事实；
* 旧的机器标准（``<root>/standards/*.json``）保留兼容，但不再是主路径。
"""

from __future__ import annotations

import contextlib
import re
import time
from pathlib import Path
from typing import Any

DOC_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{1,63}$")
MAX_DOC_CHARS = 50_000


class StandardsDocError(ValueError):
    """标准文档不合法或不存在。"""


def _root(root: str | Path) -> Path:
    return Path(root) / "standards_docs"


def _atomic_write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    tmp.replace(path)


def _title_of(name: str, content: str) -> str:
    for line in content.splitlines():
        stripped = line.strip()
        if stripped.startswith("#"):
            return stripped.lstrip("#").strip() or name
        if stripped:
            return stripped[:60]
    return name


def _updated_at(path: Path) -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(path.stat().st_mtime))


def list_docs(root: str | Path) -> list[dict[str, Any]]:
    """列出文档（只读元数据；缺目录是合法零态）。"""
    directory = _root(root)
    if not directory.is_dir():
        return []
    rows: list[dict[str, Any]] = []
    for entry in sorted(directory.glob("*.md"), key=lambda item: item.name):
        try:
            content = entry.read_text(encoding="utf-8")
        except OSError:
            continue
        rows.append(
            {
                "name": entry.stem,
                "title": _title_of(entry.stem, content),
                "chars": len(content),
                "updated_at": _updated_at(entry),
            }
        )
    return rows


def get_doc(root: str | Path, name: str) -> dict[str, Any]:
    path = _path(root, name)
    try:
        content = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise StandardsDocError(f"没有找到标准文档 {name!r}。") from exc
    return {
        "name": name,
        "title": _title_of(name, content),
        "content": content,
        "updated_at": _updated_at(path),
    }


def save_doc(root: str | Path, name: str, content: str) -> dict[str, Any]:
    if not DOC_NAME_RE.match(name):
        raise StandardsDocError("文档名只允许小写字母/数字/下划线/连字符，且以字母或数字开头。")
    if len(content) > MAX_DOC_CHARS:
        raise StandardsDocError(f"文档超过 {MAX_DOC_CHARS} 字符上限。")
    path = _path(root, name)
    _atomic_write(path, content if content.endswith("\n") else content + "\n")
    return get_doc(root, name)


def delete_doc(root: str | Path, name: str) -> None:
    path = _path(root, name)
    if not path.is_file():
        raise StandardsDocError(f"没有找到标准文档 {name!r}。")
    with contextlib.suppress(FileNotFoundError):
        path.unlink()


def documents_text(root: str | Path, *, limit: int = 40_000) -> str:
    """把全部文档拼成给模型看的上下文（总量封顶，按名字排序，来源可引用）。"""
    parts: list[str] = []
    used = 0
    for row in list_docs(root):
        try:
            doc = get_doc(root, str(row["name"]))
        except StandardsDocError:
            continue
        block = f"# 文档：{row['name']}\n{doc['content'].strip()}\n"
        if used + len(block) > limit:
            break
        parts.append(block)
        used += len(block)
    return "\n".join(parts)


def _path(root: str | Path, name: str) -> Path:
    if not DOC_NAME_RE.match(name):
        raise StandardsDocError("文档名不合法。")
    return _root(root) / f"{name}.md"


__all__ = [
    "DOC_NAME_RE",
    "MAX_DOC_CHARS",
    "StandardsDocError",
    "delete_doc",
    "documents_text",
    "get_doc",
    "list_docs",
    "save_doc",
]
