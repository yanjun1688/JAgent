"""计划期引用校验（W2）：冻结前把「确定不可能」的跨步引用挡下来。

R4 之后边界很清楚，分两层：

1. **结构层**：与阶段二**同一套遍历**（`reference_path.walk`），策略 `MONOTONE`——
   只拒「确定不可能」，不确定一律放行。schema 按**合同**解释（X1）：非空的
   `properties` 视为该层全集；空/缺失的 `properties` 视为不透明、放行。
   不变量：`structure_reject(S, P) ⇒ 对任意满足合同的值 V，binder+coerce(V,P) 必失败`。
2. **预测层**（Y1）：只拒「容器 ↔ 标量」的结构性错配；`string → integer` 这类
   可能被 `coerce_to_schema` 修好的组合**放行**。单位检查不在计划期做——派发时的
   `_guard_unit` 拿到的是真实值，比计划期猜更准。

图级检查（步骤不存在 / 自引用 / 下游引用）仍在本模块，不属于路径引擎。
"""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from typing import Any

from .contracts import Step, ToolSpec
from .reference_path import (
    Policy,
    Reference,
    ReferencePathError,
    SchemaNode,
    iter_reference_errors,
    iter_references,
    render_check,
    schema_type_names,
    walk,
)
from .types import FrozenPlan

#: 当前计划期严格度口径，写进 `run.started.env.reference_policy`（回放/AB 对账用）。
#: X1 = 合同封闭（缺失键即拒）；Y1 = 容器↔标量预测层。
#: 将来按模型放宽时，改这里 + 对应实现（`SchemaNode.closed` / `_prediction_issues`）。
REFERENCE_POLICY = "x1-closed+y1"


def check_references(
    plan: FrozenPlan,
    schemas: Mapping[str, Mapping[str, Any]],
    specs: Mapping[str, ToolSpec],
) -> list[str]:
    """结构层 + 预测层的问题清单（空 = 通过）。`schemas` 是"工具名 → 输出结构"。"""
    issues = _syntax_issues(plan)
    for step, arg_key, reference in _references_of(plan):
        problem, leaf = _walk_one(step, arg_key, reference, plan, schemas)
        if problem is not None:
            issues.append(problem)
            continue
        if leaf is not None:
            issues.extend(_prediction_issues(step, arg_key, reference, leaf, specs))
    return issues


def _syntax_issues(plan: FrozenPlan) -> list[str]:
    issues: list[str] = []
    for step in plan.steps:
        if not isinstance(step.args, Mapping):
            continue
        for arg_key, value in step.args.items():
            for raw, problem in iter_reference_errors(value):
                issues.append(f"{step.id}.{arg_key}: 引用 {raw} {render_check(problem)}")
    return issues


def reference_issues(
    plan: FrozenPlan,
    schemas: Mapping[str, Mapping[str, Any]],
    specs: Mapping[str, ToolSpec],
) -> list[dict[str, Any]]:
    """`plan.rejected` 里引用类问题的**唯一**形状：`{code: "reference", detail}`。

    问题有两种来源：确定性校验是 `{code, detail}`，引用校验也统一成同一形状
    （`code="reference"`）；两个调用点（首次冻结 / replan）共用本函数，
    避免各写一份形状。
    """
    return [{"code": "reference", "detail": text} for text in check_references(plan, schemas, specs)]


def _references_of(plan: FrozenPlan) -> Iterator[tuple[Step, str, Reference]]:
    for step in plan.steps:
        if not isinstance(step.args, Mapping):
            continue
        for key, value in step.args.items():
            for reference in iter_references(value):
                yield step, str(key), reference


def _walk_one(
    step: Step,
    arg_key: str,
    reference: Reference,
    plan: FrozenPlan,
    schemas: Mapping[str, Mapping[str, Any]],
) -> tuple[str | None, dict[str, Any] | None]:
    """图级检查 + 结构层遍历；返回 (问题文字, 叶子 schema)。

    叶子为 None 表示「没有可校验的声明结构」（放行）。
    """
    head = reference.step_id
    if head == step.id:
        return f"{step.id}.{arg_key}: 引用 {reference.text} 指向自身（自引用永远拿不到值）", None
    if head.lower() == step.id.lower():
        # 大小写写错的"自引用"：提示原始 id，不能让模型去写当前步。
        return (
            f"{step.id}.{arg_key}: 引用 {reference.text} 指向自身（步骤 id 大小写敏感，应为 {step.id!r}）",
            None,
        )
    upstream = next((item for item in plan.steps if item.id == head), None)
    if upstream is None:
        similar = next((item.id for item in plan.steps if item.id != step.id and item.id.lower() == head.lower()), "")
        hint = f"（步骤 id 大小写敏感，是否想写 {similar!r}？）" if similar else ""
        return f"{step.id}.{arg_key}: 引用了不存在的步骤 {head!r}{hint}", None
    if step.id in _ancestors(plan, head):
        # 被引用的步（直接或间接）依赖当前步：补依赖会成环，执行期才报就晚了。
        return f"{step.id}.{arg_key}: 引用 {reference.text} 指向下游步骤（{head} 依赖 {step.id}，会形成环）", None
    # 依赖不在这里卡：`freeze` 会把"被引用的步"自动补进 depends_on（见 planning.to_steps）。
    # 校验器只负责"这个步存不存在、方向对不对"，不要求模型手填依赖（否则会误拒合法计划）。

    schema = schemas.get(upstream.tool)
    if not isinstance(schema, Mapping) or not schema:
        return None, None  # 没有结构可校验：放行，交给执行期

    try:
        leaf = walk(SchemaNode(schema), reference.segments, policy=Policy.MONOTONE)
    except ReferencePathError as problem:
        return f"{step.id}.{arg_key}: 引用 {reference.text} {render_check(problem)}", None
    if not isinstance(leaf, SchemaNode):
        return None, None  # 结构不确定：放行
    return None, dict(leaf.schema)


def _prediction_issues(
    step: Step,
    arg_key: str,
    reference: Reference,
    leaf_schema: Mapping[str, Any],
    specs: Mapping[str, ToolSpec],
) -> list[str]:
    """Y1：只拒"容器 ↔ 标量"的结构性错配；可能被 coerce 修好的组合放行。

    这一层是**策略**，不是不变量的一部分：将来按模型放宽时，让本函数直接返回 []
    即可退化为纯结构校验；`walk` 与绑定都不依赖它，别在结构层里加类型特判。
    """
    raw_arg = step.args.get(arg_key) if isinstance(step.args, Mapping) else None
    if not isinstance(raw_arg, str):
        return []
    spec = specs.get(step.tool)
    if spec is None:
        return []
    declared = ((spec.args_schema or {}).get("properties") or {}).get(arg_key)
    if not isinstance(declared, Mapping):
        return []
    raw_declared_type = declared.get("type")
    declared_types = set(schema_type_names(raw_declared_type))
    if not declared_types:
        return []
    upstream = _schema_types(leaf_schema)
    if not upstream:
        return []
    upstream_structural = upstream & {"array", "object"}
    upstream_scalar = upstream - upstream_structural
    declared_structural = declared_types & {"array", "object"}
    declared_scalar = declared_types - declared_structural
    structural_ok = bool(upstream_structural & declared_structural)
    scalar_ok = bool(upstream_scalar and declared_scalar)
    if not structural_ok and not scalar_ok:
        return [f"{step.id}.{arg_key}: 需要 {raw_declared_type}，引用 {reference.text} 是 {'/'.join(sorted(upstream))}"]
    return []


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


def _schema_types(schema: Mapping[str, Any]) -> set[str]:
    """叶子 schema 的可能类型；数组/对象都算其自身。"""
    return set(schema_type_names(schema.get("type")))
