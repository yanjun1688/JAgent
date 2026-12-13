"""计划期引用校验（W2）：上游结构 → 下游入参，冻结前就对账。

第一性原理：跨步引用（`{{t1.data.item[0].thscode}}`）是**编译期就该检查的
数据流**，不是运行期才发现的字符串。等执行到那一步才发现字段名错、类型错，
代价是"一次执行 + 一次 replan + 一次模型调用"。

检查四件事，都只读**结构**、不读数据：
0. 引用不能指向自己或下游（自引用永远拿不到值；下游引用会形成环）；
1. 引用路径在上游的输出结构里存在（用与绑定相同的容错匹配：大小写/单复数/下标）；
2. 上游该字段的类型能喂给下游声明的入参类型；
3. 单位能对上（字段说明写"毫秒"而引用的是日期字符串 → 当场拦）。

拿不到上游结构时**放行**：校验是加速器，不是新的事实源；宁可执行期报错，
也不要因为"没学到结构"把合法计划拒掉。
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any

from .contracts import Step, ToolSpec
from .harness.binding import split_reference
from .types import FrozenPlan

#: 下游声明类型 → 可接受的上游类型。
#: 下游声明类型 → 可接受的上游类型。与 `binding.coerce_to_schema` 的可转换性一致：
#: 整数能进字符串参数、数字能进整数参数（运行时本来就会转），计划期不该拒。
_TYPE_COMPATIBLE: dict[str, set[str]] = {
    "integer": {"integer", "number"},
    "number": {"integer", "number"},
    "string": {"string", "integer", "number", "boolean"},
    "boolean": {"boolean", "string"},
    "array": {"array"},
    "object": {"object"},
}

_MILLISECOND_HINT = "毫秒"


def check_references(
    plan: FrozenPlan,
    schemas: Mapping[str, Mapping[str, Any]],
    specs: Mapping[str, ToolSpec],
) -> list[str]:
    """返回问题清单（空 = 通过）。`schemas` 是"工具名 → 输出结构"。"""
    issues: list[str] = []
    for step in plan.steps:
        if not isinstance(step.args, Mapping):
            continue
        for key, value in step.args.items():
            for reference in _references_in(value):
                issues.extend(_check_one(step, key, reference, plan, schemas, specs))
    return issues


def reference_issues(
    plan: FrozenPlan,
    schemas: Mapping[str, Mapping[str, Any]],
    specs: Mapping[str, ToolSpec],
) -> list[dict[str, Any]]:
    """`plan.rejected` 里引用类问题的**唯一**形状：`{kind: "reference", detail}`。

    问题有两种来源：确定性校验是 `{code, detail}`，引用校验是这里；
    两个调用点（首次冻结 / replan）共用本函数，避免各写一份形状。
    """
    return [{"kind": "reference", "detail": text} for text in check_references(plan, schemas, specs)]


#: 与执行器 `_BINDING` 同源：`{{step_id.path}}`，step_id 必须有、且路径至少一段。
#: 不含点的 `{{title}}`、`{{ 1 + 2 }}` 不是引用，不参与校验。
_REFERENCE = re.compile(r"\{\{\s*([A-Za-z0-9_\-]+)\.([^{}]+?)\s*\}\}")


def referenced_keys(value: Any) -> set[str]:
    """参数（任意嵌套）里被引用的步骤 id 集合；冻结时用来补依赖。"""
    if isinstance(value, str):
        return {match.group(1) for match in _REFERENCE.finditer(value)}
    if isinstance(value, Mapping):
        return {key for item in value.values() for key in referenced_keys(item)}
    if isinstance(value, (list, tuple)):
        return {key for item in value for key in referenced_keys(item)}
    return set()


def _references_in(value: Any) -> list[str]:
    """从参数里找出真正的跨步引用（`step.path`）。"""
    if isinstance(value, str):
        return [match.group(0).strip("{} ").strip() for match in _REFERENCE.finditer(value)]
    if isinstance(value, Mapping):
        return [ref for item in value.values() for ref in _references_in(item)]
    if isinstance(value, (list, tuple)):
        return [ref for item in value for ref in _references_in(item)]
    return []


def _check_one(
    step: Step,
    arg_key: str,
    reference: str,
    plan: FrozenPlan,
    schemas: Mapping[str, Mapping[str, Any]],
    specs: Mapping[str, ToolSpec],
) -> list[str]:
    segments = split_reference(reference)
    if not segments:
        return [f"{step.id}.{arg_key}: 空引用 {reference!r}"]
    head, path = segments[0], segments[1:]
    if head == step.id:
        return [f"{step.id}.{arg_key}: 引用 {reference} 指向自身（自引用永远拿不到值）"]
    if head.lower() == step.id.lower():
        # 大小写写错的"自引用"：此时提示原始 id 才是对的，不能让模型去写当前步。
        return [f"{step.id}.{arg_key}: 引用 {reference} 指向自身（步骤 id 大小写敏感，应为 {step.id!r}）"]
    upstream = next((item for item in plan.steps if item.id == head), None)
    if upstream is None:
        similar = next((item.id for item in plan.steps if item.id != step.id and item.id.lower() == head.lower()), "")
        hint = f"（步骤 id 大小写敏感，是否想写 {similar!r}？）" if similar else ""
        return [f"{step.id}.{arg_key}: 引用了不存在的步骤 {head!r}{hint}"]
    if step.id in _ancestors(plan, head):
        # 被引用的步（直接或间接）依赖当前步：补依赖会成环，执行期才报就晚了。
        return [f"{step.id}.{arg_key}: 引用 {reference} 指向下游步骤（{head} 依赖 {step.id}，会形成环）"]
    # 依赖不在这里卡：`freeze` 会把"被引用的步"自动补进 depends_on（见 planning.to_steps）。
    # 校验器只负责"这个步存不存在、方向对不对"，不要求模型手填依赖（否则会误拒合法计划）。

    schema = schemas.get(upstream.tool)
    if not isinstance(schema, Mapping) or not schema:
        return []  # 没有结构可校验：放行，交给执行期

    resolved, error = _walk(schema, path)
    if error is not None:
        return [f"{step.id}.{arg_key}: 引用 {reference} {error}"]
    return _check_types(step, arg_key, reference, resolved, specs)


def _ancestors(plan: FrozenPlan, step_id: str) -> set[str]:
    """依赖闭包（沿 depends_on 向上走）。

    不含自身——**除非**图上存在经过自身的环：环上的 `step_id` 会被收进来。
    R3 的方向判定正是依赖这个语义（闭包含当前步 ⇒ 引用会成环）。
    """
    deps = {step.id: tuple(step.depends_on) for step in plan.steps}
    seen: set[str] = set()
    stack = list(deps.get(step_id, ()))
    while stack:
        current = stack.pop()
        if current in seen:
            continue
        seen.add(current)
        stack.extend(deps.get(current, ()))
    return seen


def _walk(schema: Mapping[str, Any], segments: list[str]) -> tuple[dict[str, Any] | None, str | None]:
    """在 JSON Schema 上走路径；返回 (叶子 schema, 错误描述)。"""
    current: Any = schema
    walked = ""
    for segment in segments:
        walked = f"{walked}.{segment}" if walked else segment
        if not isinstance(current, Mapping):
            return None, f"的 {walked} 无法继续（上一级不是对象）"
        kind = current.get("type")
        if kind == "array":
            items = current.get("items")
            if not isinstance(items, Mapping):
                return {}, None  # 元素结构未知：放行
            if segment.lstrip("-").isdigit():
                current = items
                continue
            return None, f"的 {walked} 需要下标，实际写了 {segment!r}"
        properties = current.get("properties")
        if not isinstance(properties, Mapping) or not properties:
            return {}, None  # 自由对象 / 空对象：结构未知，放行
        if segment.lstrip("-").isdigit():
            # 模型常把 `data.item[0]` 写成 `data.0`：唯一数组容器自动下钻。
            arrays = [
                key for key, item in properties.items() if isinstance(item, Mapping) and item.get("type") == "array"
            ]
            if len(arrays) == 1:
                current = properties[arrays[0]]
                walked = f"{walked}.{arrays[0]}"
                current = current.get("items") if isinstance(current, Mapping) else None
                if not isinstance(current, Mapping):
                    return {}, None
                continue
            if len(arrays) > 1:
                return None, f"的 {walked} 不知道该进哪个列表（候选：{', '.join(arrays)}）"
        found = _match_key(properties, segment)
        if found is None:
            available = ", ".join(str(key) for key in properties) or "(空)"
            return None, f"的 {walked} 不存在；可用字段：{available}"
        current = properties[found]
    return current if isinstance(current, dict) else {}, None


def _match_key(properties: Mapping[str, Any], segment: str) -> str | None:
    if segment in properties:
        return segment
    lowered = [key for key in properties if str(key).lower() == segment.lower()]
    if len(lowered) == 1:
        return lowered[0]
    target = _singular(segment)
    matched = [key for key in properties if _singular(str(key)) == target]
    return matched[0] if len(matched) == 1 else None


def _singular(word: str) -> str:
    lowered = word.lower()
    return lowered[:-1] if lowered.endswith("s") and len(lowered) > 1 else lowered


def _check_types(
    step: Step,
    arg_key: str,
    reference: str,
    resolved: Mapping[str, Any] | None,
    specs: Mapping[str, ToolSpec],
) -> list[str]:
    if not isinstance(resolved, Mapping):
        return []
    spec = specs.get(step.tool)
    declared = _declared_arg(spec, arg_key)
    upstream_types = _schema_types(resolved)
    if not declared or not upstream_types:
        return []

    declared_type, declared_description = declared
    compatible = _TYPE_COMPATIBLE.get(declared_type)
    if compatible is None:
        return []
    if upstream_types & compatible:
        return []
    if declared_type == "integer" and _MILLISECOND_HINT in declared_description:
        return [
            f"{step.id}.{arg_key}: 需要毫秒时间戳，引用 {reference} 是 "
            f"{'/'.join(sorted(upstream_types))}（多半是日期字符串，应取 *_ms/时间戳字段）"
        ]
    return [f"{step.id}.{arg_key}: 需要 {declared_type}，引用 {reference} 是 {'/'.join(sorted(upstream_types))}"]


def _declared_arg(spec: ToolSpec | None, key: str) -> tuple[str, str] | None:
    if spec is None:
        return None
    properties = (spec.args_schema or {}).get("properties") or {}
    declared = properties.get(key)
    if not isinstance(declared, Mapping):
        return None
    kind = declared.get("type")
    if not isinstance(kind, str):
        return None
    return kind, str(declared.get("description") or "")


def _schema_types(schema: Mapping[str, Any]) -> set[str]:
    """叶子 schema 的可能类型；数组/对象都算其自身。"""
    kind = schema.get("type")
    if isinstance(kind, str):
        return {kind}
    if isinstance(kind, list):
        return {item for item in kind if isinstance(item, str)}
    return set()
