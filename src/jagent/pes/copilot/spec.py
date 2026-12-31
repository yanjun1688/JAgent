"""Copilot 工具契约定义。"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class ToolSpec:
    """单个可被 Copilot 调度的确定性业务工具契约。"""

    name: str
    category: str
    description: str
    parameters: dict[str, str]
    is_write: bool
    handler: Callable[[Mapping[str, Any]], Any]
    post_verify: Callable[[Mapping[str, Any], Any], tuple[bool, str]] | None = None

    def to_public_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "category": self.category,
            "description": self.description,
            "parameters": dict(self.parameters),
            "is_write": self.is_write,
        }


def require_str(args: Mapping[str, Any], key: str) -> str:
    val = str(args.get(key) or "").strip()
    if not val:
        raise ValueError(f"缺少必填参数: {key}")
    return val
