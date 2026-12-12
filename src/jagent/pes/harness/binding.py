"""跨步引用解析：把 `{{t1.data.item.0.thscode}}` 变成真实值。

第一性原理：Planning **看不到**工具的返回结构。MCP 工具常把结果塞进一个
不透明对象（`data: {}`），模型只能按名字猜层级，猜法必然有偏差——
单复数（`item` / `items`）、下标写法（`.0` / `[0]`）、层级多一层。

所以解析必须是三段式：

1. **严格**：按写出来的路径走，命中就返回（绝大多数情况）；
2. **容错**：某一段不存在时，在当前位置做一次受控搜索——大小写不敏感、
   单复数归一、列表元素内搜索——**只有唯一命中才采用**，多个命中视为歧义；
3. **可诊断**：失败时报出"这里到底有哪些键"，让 replan 能据此修正，
   而不是一句 not found 让整条链失败。
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any

_SEGMENT = re.compile(r"[^.\[\]]+|\[\s*(\d+)\s*\]")


class BindingError(ValueError):
    """跨步引用解析失败；消息里必须带可用键或候选，便于 replan 修正。"""


def split_reference(reference: str) -> list[str]:
    """`t1.data.items[0].thscode` → `["t1", "data", "items", "0", "thscode"]`。"""
    segments: list[str] = []
    for match in _SEGMENT.finditer(reference):
        index = match.group(1)
        segments.append(index if index is not None else match.group(0).strip())
    return [segment for segment in segments if segment]


def _singular(word: str) -> str:
    lowered = word.lower()
    return lowered[:-1] if lowered.endswith("s") and len(lowered) > 1 else lowered


def _keys(value: Mapping[str, Any]) -> str:
    return ", ".join(str(key) for key in value) or "(空对象)"


def _candidates(value: Mapping[str, Any], segment: str) -> list[str]:
    """在对象的键里找与 segment 等价的名字：大小写、单复数。"""
    exact = [key for key in value if str(key) == segment]
    if exact:
        return exact
    lowered = [key for key in value if str(key).lower() == segment.lower()]
    if lowered:
        return lowered
    target = _singular(segment)
    return [key for key in value if _singular(str(key)) == target]


def _descend(value: Any, segment: str, *, path: str) -> Any:  # noqa: C901 - 映射/列表两套规则写在一条分支链里最好读
    if isinstance(value, Mapping):
        if segment in value:
            return value[segment]
        found = _candidates(value, segment)
        if len(found) == 1:
            return value[found[0]]
        if len(found) > 1:
            raise BindingError(f"{path}: 歧义，候选 {found}")
        raise BindingError(f"{path} not found; available: {_keys(value)}")

    if isinstance(value, (list, tuple)):
        if segment.isdigit():
            index = int(segment)
            if -len(value) <= index < len(value):
                return value[index]
            raise BindingError(f"{path}: 下标 {index} 越界（长度 {len(value)}）")
        # 列表里按字段名找：只接受唯一命中。
        hits: list[Any] = []
        for item in value:
            if isinstance(item, Mapping):
                found = [key for key in item if str(key) == segment] or _candidates(item, segment)
                if found:
                    hits.extend(item[key] for key in found)
        if len(hits) == 1:
            return hits[0]
        if len(hits) > 1:
            raise BindingError(f"{path}: 列表内 {len(hits)} 个元素都有 {segment!r}，请写下标")
        raise BindingError(f"{path}: 列表元素里没有 {segment!r}")

    raise BindingError(f"{path}: {type(value).__name__} 上不能取 {segment!r}")


def resolve(reference: str, roots: Mapping[str, Any]) -> Any:
    """解析引用。`roots` 是"步 id → 该步观测"的映射。"""
    segments = split_reference(reference)
    if not segments:
        raise BindingError(f"空引用: {reference!r}")
    head, rest = segments[0], segments[1:]
    if head not in roots:
        raise BindingError(f"unknown step {head!r}; available: {sorted(roots)}")
    value: Any = roots[head]
    path = head
    for segment in rest:
        path = f"{path}.{segment}"
        value = _descend(value, segment, path=path)
    return value


def describe_shape(value: Any, *, depth: int = 0, max_keys: int = 12) -> Any:
    """把观测压成"结构样本"：给 Planning 看每层有哪些键，不含数据本体。"""
    if depth >= 4:
        return "..."
    if isinstance(value, Mapping):
        return {
            str(key): describe_shape(item, depth=depth + 1, max_keys=max_keys)
            for key, item in list(value.items())[:max_keys]
        }
    if isinstance(value, (list, tuple)):
        return [describe_shape(value[0], depth=depth + 1, max_keys=max_keys)] if value else []
    return type(value).__name__
