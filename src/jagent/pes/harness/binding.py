"""跨步引用解析：把 `{{t1.data.item[0].thscode}}` 变成真实值。

第一性原理：Planning **看不到**工具的返回结构。MCP 工具常把结果塞进一个
不透明对象（`data: {}`），模型只能按名字猜层级，猜法必然有偏差——

- 单复数（`item` / `items`）、大小写；
- 下标写法（`.0` / `[0]` / `[-1]`）；
- 层级多一层（`data.0` 而真实是 `data.item[0]`）。

所以引用语言被定义成一个小语法，解析按三段式走：

```text
path    := step ( "." segment )+
segment := name | index
index   := 数字 | "-" 数字          # 列表下标，支持负（Python 语义）
```

1. **严格**：按写出来的路径走，命中就返回（绝大多数情况）；
2. **容错**（只在"严格没命中"时启用，且要求唯一命中，绝不猜）：
   - 对象键：大小写不敏感、单复数归一；
   - 对象上遇到下标：如果只有一个列表容器，自动下钻（`data.0` → `data.item[0]`）；
   - 列表上遇到名字：在所有元素里找同名字段，唯一命中才采用。
3. **可诊断**：失败时报出"这里到底有哪些键 / 可用下标范围"，让 replan 能据此修正。

R4 之后，语法/容错/遍历都不在本模块，而在 `pes/reference_path.py`（与计划期校验
共用）。本模块只保留：绑定入口 + 诊断到 `BindingError` 的转换 + 类型对齐。

契约细节：
- 引用必须至少一段路径（`t1` 这种整步引用不再支持，`split_reference("t1")` 会抛
  `ReferencePathError`）；
- "数组"只认 `list` / `tuple`；`range` / `bytearray` 不再算数组（JSON 链路无影响）；
- 对象键按 `str` 归一（与执行器 `_jsonable` 一致）；直接传非字符串键的 mapping 时，
  只保证 JSON 归一后的键可解析（`1` 与 `"1"` 同时存在时后写覆盖）。
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from ..reference_path import (
    Policy,
    Reference,
    ReferencePathError,
    ValueNode,
    parse_reference,
    render_binding,
    schema_type_names,
    split_reference,
    walk,
)

__all__ = [
    "BindingError",
    "coerce_to_schema",
    "describe_shape",
    "resolve",
    "resolve_reference",
    "split_reference",
]


class BindingError(ValueError):
    """跨步引用解析失败；消息里必须带可用键或候选，便于 replan 修正。"""


def resolve(reference: str, roots: Mapping[str, Any]) -> Any:
    """解析引用文本（`t1.a.b` 或 `{{t1.a.b}}`），返回真实值。"""
    try:
        parsed = parse_reference(reference)
    except ReferencePathError as problem:
        raise BindingError(render_binding(problem)) from None
    return resolve_reference(parsed, roots)


def resolve_reference(reference: Reference, roots: Mapping[str, Any]) -> Any:
    """已解析引用的绑定入口（executor 用，避免二次解析）。"""
    if reference.step_id not in roots:
        raise BindingError(f"unknown step {reference.step_id!r}; available: {sorted(roots)}")
    try:
        node = walk(ValueNode(roots[reference.step_id]), reference.segments, policy=Policy.STRICT)
    except ReferencePathError as problem:
        raise BindingError(render_binding(problem)) from None
    if not isinstance(node, ValueNode):  # pragma: no cover - 值模式不会返回 None
        raise BindingError(f"{reference.text}: 无法解析")
    return node.value


def describe_shape(value: Any, *, depth: int = 0, max_keys: int = 12) -> Any:
    """把观测压成"结构样本"：给 Planning 看每层有哪些键，不含数据本体。"""
    if depth >= 4:
        return "..."
    if isinstance(value, Mapping):
        return {
            str(key): describe_shape(item, depth=depth + 1, max_keys=max_keys)
            for key, item in list(value.items())[:max_keys]
        }
    if isinstance(value, Sequence) and not isinstance(value, (str, bytes)):
        if not value:
            return []
        # 列表元素结构可能不一致（例如交易日历最后一项缺 date_ms）。
        # 采样首尾两个元素、取键的并集，缺失的键标 ?，让 Planning 知道"这个键不一定有"。
        sampled = [value[0], value[-1]] if len(value) > 1 else [value[0]]
        if all(isinstance(item, Mapping) for item in sampled):
            merged: dict[str, Any] = {}
            present: dict[str, int] = {}
            for element in sampled:
                for key, item in element.items():
                    merged.setdefault(str(key), describe_shape(item, depth=depth + 1, max_keys=max_keys))
                    present[str(key)] = present.get(str(key), 0) + 1
            for key, count in present.items():
                if count < len(sampled) and isinstance(merged[key], str):
                    merged[key] = f"{merged[key]}?"
            return [merged]
        return [describe_shape(sampled[0], depth=depth + 1, max_keys=max_keys)]
    return type(value).__name__


def coerce_to_schema(values: Mapping[str, Any], schema: Mapping[str, Any] | None) -> dict[str, Any]:
    """把绑定出来的值对齐到工具声明的 JSON 类型。

    模型常把整数写成 `"1765468800000\n"`（来自 shell stdout）、把字符串写成数字，
    这类偏差由**声明**来决定怎么修，而不是等工具报 invalid_args。
    只处理标量；数组/对象/未声明类型一律原样透传。
    """
    properties = (schema or {}).get("properties") or {}
    out = dict(values)
    for key, declared_spec in properties.items():
        if key not in out or not isinstance(declared_spec, Mapping):
            continue
        declared = declared_spec.get("type")
        try:
            out[key] = _coerce_scalar(out[key], declared)
        except (TypeError, ValueError):
            raise BindingError(f"{key}: 需要 {declared}，得到 {out[key]!r}") from None
        _guard_unit(key, out[key], declared_spec)
    return out


#: 毫秒时间戳的合理下限（2001-09-09）。`YYYYMMDD` 这类 8 位数远小于它。
_MILLISECOND_FLOOR = 1_000_000_000_000


def _guard_unit(key: str, value: Any, declared_spec: Mapping[str, Any]) -> None:
    """按字段说明里的**单位**做一次理智检查。

    类型对不代表语义对：`start` 声明是 integer、"毫秒 Unix 时间戳"，
    传 20251219（YYYYMMDD）也是 integer，但送进工具只会得到
    "Invalid parameter format"。在这里当场说清"看起来是什么"，
    replan 才能改对。
    """
    description = str(declared_spec.get("description") or "")
    is_millis = "毫秒" in description or "millisecond" in description.lower()
    if not (is_millis and isinstance(value, int) and not isinstance(value, bool)):
        return
    if value < _MILLISECOND_FLOOR:
        raise BindingError(f"{key}: 需要毫秒 Unix 时间戳，得到 {value}（看起来是 YYYYMMDD 之类的日期数字，不是时间戳）")


def _coerce_integer(value: Any) -> Any:
    if isinstance(value, str):
        return int(value.strip())
    if isinstance(value, float):
        return int(value)
    return value


def _coerce_number(value: Any) -> Any:
    if isinstance(value, str):
        return float(value.strip())
    if isinstance(value, int) and not isinstance(value, bool):
        return float(value)
    return value


def _coerce_boolean(value: Any) -> Any:
    if isinstance(value, str):
        lowered = value.strip().lower()
        if lowered in ("true", "1", "yes"):
            return True
        if lowered in ("false", "0", "no"):
            return False
        raise ValueError(lowered)
    return value


def _coerce_string(value: Any) -> Any:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return str(value)
    return value


_COERCERS = {
    "integer": _coerce_integer,
    "number": _coerce_number,
    "boolean": _coerce_boolean,
    "string": _coerce_string,
}


def _coerce_scalar(value: Any, declared: Any) -> Any:
    """按声明的 JSON 类型（含 nullable 联合类型）对齐标量；非标量原样透传。"""
    names = schema_type_names(declared)
    if not names:
        return value
    if value is None and "null" in names:
        return None
    failure: TypeError | ValueError | None = None
    saw_coercer = False
    for name in names:
        coercer = _COERCERS.get(name)
        if coercer is None:
            continue
        saw_coercer = True
        try:
            return coercer(value)
        except (TypeError, ValueError) as exc:
            failure = exc
    if saw_coercer and failure is not None:
        raise failure
    return value
