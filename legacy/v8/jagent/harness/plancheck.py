"""JAgent v8 · Planner 草稿校验（D-062：只认工具合同，不认表达式）。

只在 Planner 成稿前检查它自己的草稿；不合格就丢弃重试，不返回半成品。
它只做确定性检查，不调模型、不改计划。

D-062 之后没有 `verify.expr`。一条验证声明只能是：

* ``None`` —— 该工具**没有**声明任何后置条件（MCP/不透明工具），只能 execution_only；
* ``Verify(postcondition=...)`` —— id 必须是该工具合同里声明过的，参数必须是该
  后置条件允许的，且后置条件读到的观测必须由工具声明且来源可采信。

工具声明了后置条件却选 ``None`` 也拒：否则 execution_only 就成了"跳过合同"的
默认逃生门（见 D-062 评审修订 R1）。执行仍可不带合同——但那是工具没有合同，
不是 Planner 主动绕过。

`needs ⊆ provides` 仍保留：断言/步骤想读的观测，必须是该工具真的会产出的。
`evidence_requires` 同理：`step_id` 必须存在，`field` 必须是该步工具声明过的观测名。

`args` 也按工具 `args_schema` 做规划期检查：必填键缺失直接拒；非模板参数做类型校验。
含 ``{{step.path}}`` 的参数在规划期还是字符串，类型校验跳过，避免误杀模板引用。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import jsonschema
from jsonschema.exceptions import SchemaError, ValidationError

from ..contracts import POSTCONDITION_PARAMS, Plan, PostconditionSpec, ToolSpec, Verify, is_trusted_observation


@dataclass(frozen=True)
class PlanIssue:
    code: str
    step_id: str
    detail: str

    def as_dict(self) -> dict[str, str]:
        return {"code": self.code, "step_id": self.step_id, "detail": self.detail}


def _declared(spec: ToolSpec, postcondition: str) -> PostconditionSpec | None:
    for item in spec.postconditions:
        if item.id == postcondition:
            return item
    return None


def _has_template(value: Any) -> bool:
    """参数里是否还有 ``{{step.path}}`` 引用。

    规划期模板值仍是字符串，最终可能是 integer/object；此时只能查必填键，
    不能拿最终类型去误杀模板引用。
    """
    if isinstance(value, str):
        return "{{" in value and "}}" in value
    if isinstance(value, dict):
        return any(_has_template(item) for item in value.values())
    if isinstance(value, (list, tuple)):
        return any(_has_template(item) for item in value)
    return False


def _check_args(step: Any, spec: ToolSpec) -> list[PlanIssue]:
    """按工具 args_schema 做规划期参数检查（必填 + 非模板类型）。"""
    schema = spec.args_schema
    if not isinstance(schema, dict) or not schema:
        return []
    args = step.args if isinstance(step.args, dict) else {}
    issues: list[PlanIssue] = []

    required = schema.get("required")
    if isinstance(required, list):
        missing = [str(name) for name in required if isinstance(name, str) and name not in args]
        if missing:
            issues.append(
                PlanIssue(
                    "ARGS_REQUIRED",
                    step.id,
                    f"{spec.name} 缺少必填参数 {missing}；当前参数：{sorted(args)}",
                )
            )

    if _has_template(args):
        return issues

    try:
        jsonschema.validate(instance=args, schema=schema)
    except ValidationError as exc:
        path = ".".join(str(part) for part in exc.absolute_path) or "args"
        issues.append(PlanIssue("ARGS_INVALID", step.id, f"{spec.name} 参数 {path}: {exc.message}"))
    except SchemaError as exc:
        issues.append(PlanIssue("ARGS_SCHEMA_INVALID", step.id, f"{spec.name} 的 args_schema 非法：{exc.message}"))
    return issues


def _check_params(
    step_id: str,
    spec: ToolSpec,
    verify: Verify,
    declared: PostconditionSpec,
) -> list[PlanIssue]:
    """参数只接受后置条件合同允许的键；observation_present 还要看观测声明与来源。"""
    allowed = POSTCONDITION_PARAMS.get(declared.id, frozenset())
    raw = dict(verify.params or {})
    issues: list[PlanIssue] = []
    unknown = sorted(set(raw) - allowed)
    if unknown:
        issues.append(
            PlanIssue(
                "POSTCONDITION_BAD_PARAMS",
                step_id,
                f"{declared.id} 不接受参数 {unknown}；允许：{sorted(allowed)}",
            )
        )
        return issues

    params = {**declared.params, **raw}
    if declared.id == "observation_present":
        name = params.get("name")
        if not isinstance(name, str) or not name:
            issues.append(PlanIssue("POSTCONDITION_BAD_PARAMS", step_id, "observation_present 需要 name"))
        elif name not in spec.observations:
            issues.append(
                PlanIssue(
                    "OBSERVATION_UNDECLARED",
                    step_id,
                    f"observation_present 引用 {name!r}，但 {spec.name} 只产出 {list(spec.observations)}",
                )
            )
        elif not is_trusted_observation(spec, name):
            provenance = spec.observation_provenance.get(name)
            detail = (
                f"观测 {name!r} 没有声明 observation_provenance，不能当合同证据"
                if provenance is None
                else f"观测 {name!r} 的来源 {provenance} 不可采信，不能当合同证据"
            )
            issues.append(PlanIssue("OBSERVATION_UNPROVENANCED", step_id, detail))
    elif declared.id == "exit_code_zero":
        if "exit_code" not in spec.observations:
            issues.append(PlanIssue("OBSERVATION_UNDECLARED", step_id, "exit_code_zero 需要观测 exit_code"))
        elif not is_trusted_observation(spec, "exit_code"):
            provenance = spec.observation_provenance.get("exit_code")
            detail = (
                "观测 'exit_code' 没有声明 observation_provenance，不能当合同证据"
                if provenance is None
                else f"观测 'exit_code' 的来源 {provenance} 不可采信，不能当合同证据"
            )
            issues.append(PlanIssue("OBSERVATION_UNPROVENANCED", step_id, detail))
    elif declared.id == "read_back_matches" and spec.read_back is None:
        issues.append(
            PlanIssue(
                "POSTCONDITION_UNAVAILABLE",
                step_id,
                "工具没有声明 read_back，read_back_matches 不可用",
            )
        )
    elif declared.id == "schema_valid" and not isinstance(spec.observations_schema, dict):
        issues.append(
            PlanIssue("POSTCONDITION_UNAVAILABLE", step_id, "工具没有声明 observations_schema，schema_valid 不可用")
        )
    return issues


def check_plan(  # noqa: C901 - 预存复杂度热点（架构审计 §3 P1-1 God Object），待专项重构；门禁仍拦截新增热点
    plan: Plan,
    specs: dict[str, ToolSpec],
    *,
    max_steps: int = 8,
) -> list[PlanIssue]:
    issues: list[PlanIssue] = []

    if not plan.steps:
        return [PlanIssue("EMPTY_PLAN", "", "计划没有任何步骤")]
    if len(plan.steps) > max_steps:
        issues.append(PlanIssue("TOO_MANY_STEPS", "", f"{len(plan.steps)} > {max_steps}"))

    seen: set[str] = set()
    for step in plan.steps:
        if not step.id:
            issues.append(PlanIssue("EMPTY_STEP_ID", "", "步骤缺少 id"))
            continue
        if step.id in seen:
            issues.append(PlanIssue("DUPLICATE_STEP_ID", step.id, "步骤 id 重复"))
        seen.add(step.id)

        spec = specs.get(step.tool)
        if spec is None:
            issues.append(PlanIssue("UNKNOWN_TOOL", step.id, f"工具 {step.tool!r} 未注册"))
            continue

        issues.extend(_check_args(step, spec))

        for dep in step.depends_on:
            if dep not in {s.id for s in plan.steps}:
                issues.append(PlanIssue("UNKNOWN_DEPENDENCY", step.id, f"依赖 {dep!r} 不存在"))

        if step.verify is None:
            if spec.postconditions:
                available = ", ".join(item.id for item in spec.postconditions)
                issues.append(
                    PlanIssue(
                        "POSTCONDITION_REQUIRED",
                        step.id,
                        f"{spec.name} 声明了后置条件（{available}）；要执行就把其中一个写进 verify",
                    )
                )
            continue

        postcondition = step.verify.postcondition
        if not isinstance(postcondition, str) or not postcondition:
            issues.append(PlanIssue("BAD_POSTCONDITION", step.id, "postcondition 必须是非空字符串"))
            continue
        declared = _declared(spec, postcondition)
        if declared is None:
            available = ", ".join(item.id for item in spec.postconditions) or "（无）"
            issues.append(
                PlanIssue(
                    "POSTCONDITION_UNDECLARED",
                    step.id,
                    f"后置条件 {postcondition!r} 不在 {spec.name} 的合同里；可用：{available}",
                )
            )
            continue
        issues.extend(_check_params(step.id, spec, step.verify, declared))

        if step.verify.needs:
            missing = [n for n in step.verify.needs if n not in spec.observations]
            if missing:
                issues.append(
                    PlanIssue(
                        "NEEDS_NOT_PROVIDED",
                        step.id,
                        f"要读 {missing}，但 {spec.name} 只产出 {list(spec.observations)}",
                    )
                )

    by_id = plan.by_id()
    for req in plan.evidence_requires:
        ev_step = by_id.get(req.step_id)
        if ev_step is None:
            issues.append(
                PlanIssue(
                    "EVIDENCE_STEP_UNKNOWN",
                    req.step_id,
                    f"evidence_requires 引用了不存在的步骤 {req.step_id!r}",
                )
            )
            continue
        spec = specs.get(ev_step.tool)
        if spec is None:
            # 未知工具已由上面的 UNKNOWN_TOOL 报过，不在这里重复。
            continue
        if req.field not in spec.observations:
            issues.append(
                PlanIssue(
                    "EVIDENCE_FIELD_UNDECLARED",
                    ev_step.id,
                    f"evidence_requires 引用 {req.field!r}，但 {spec.name} 只产出 {list(spec.observations)}",
                )
            )

    try:
        plan.order()
    except ValueError as exc:  # 环或未知依赖
        issues.append(PlanIssue("CYCLIC_OR_BROKEN", "", str(exc)))

    return issues


def first_message(issues: list[PlanIssue]) -> str:
    if not issues:
        return ""
    head = issues[0]
    where = f"（第 {head.step_id} 步）" if head.step_id else ""
    return f"{head.code}{where}: {head.detail}"
