"""Copilot 工具契约定义。"""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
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
    #: Optional JSON Schema primitive type per parameter (defaults to string).
    parameter_types: dict[str, str] = field(default_factory=dict)
    #: Per-tool pre/post hooks, in addition to registry-level hooks.
    pre_hooks: tuple[Callable[..., Any], ...] = ()
    post_hooks: tuple[Callable[..., Any], ...] = ()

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


def coerce_bool(value: Any, default: bool = False) -> bool:
    """Accept JSON booleans and the string forms emitted by text-only models."""
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    text = str(value).strip().lower()
    if text in ("1", "true", "yes", "y", "on", "是", "需要"):
        return True
    if text in ("0", "false", "no", "n", "off", "否", "不需要"):
        return False
    return bool(value)


def coerce_mapping(value: Any, name: str = "参数") -> dict[str, Any]:
    """Accept a mapping or a JSON object string; fail closed on other shapes."""
    if value in (None, ""):
        return {}
    if isinstance(value, Mapping):
        return dict(value)
    if isinstance(value, str):
        try:
            parsed = json.loads(value)
        except ValueError as exc:
            raise ValueError(f"{name} 必须是 JSON 对象") from exc
        if isinstance(parsed, Mapping):
            return dict(parsed)
    raise ValueError(f"{name} 必须是对象")
