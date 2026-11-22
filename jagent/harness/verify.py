"""JAgent v8 · 合同后置条件求值（D-062：执行，不是真理）。

验证不再判断"模型写的文本对不对"，只判断两件可判定的事：

1. 工具合同里声明的**通用后置条件**是否为真（`contract`）；
2. 没有后置条件时，只确认工具执行成功（`execution_only`）。

因此本模块没有表达式求值、没有弱断言探测、没有 LLM 参与。后置条件只有 v1
的四个通用 id（见 `contracts.POSTCONDITION_PARAMS`），新增 id 必须走设计评审；
新增**工具**只加 `ToolSpec` 数据，不改这里。

判不了不是通过：合同要求的观测缺失、来源不可采信、参数非法、schema 校验失败，
一律判 fail 并写清原因。工具自己自报的 `ok` 永远不是完成证据（I10）。
"""

from __future__ import annotations

from typing import Any

import jsonschema
from jsonschema.exceptions import SchemaError, ValidationError

from ..contracts import (
    POSTCONDITION_PARAMS,
    TRUSTED_PROVENANCE,
    PostconditionSpec,
    Step,
    StepOutcome,
    ToolSpec,
    VerificationKind,
    VerifyOutcome,
)

#: 执行器读回后写进观测的名字（不是工具自报，来源固定为 read_back）。
READ_BACK_OBSERVATION = "completion_matched"

_DETAIL_LIMIT = 200


def _short(value: Any, limit: int = _DETAIL_LIMIT) -> str:
    text = repr(value)
    return text if len(text) <= limit else text[:limit] + "…"


def _check(postcondition: str, passed: bool, detail: str) -> dict[str, Any]:
    return {"postcondition": postcondition, "passed": passed, "detail": detail}


def _failed(postcondition: str, reason: str) -> VerifyOutcome:
    return VerifyOutcome(
        passed=False,
        checks=(_check(postcondition, False, reason),),
        reason=reason,
        verification=VerificationKind.CONTRACT.value,
        postcondition=postcondition,
    )


def _declared(spec: ToolSpec, postcondition: str) -> PostconditionSpec | None:
    for item in spec.postconditions:
        if item.id == postcondition:
            return item
    return None


def _params_of(step: Step, declared: PostconditionSpec) -> dict[str, Any]:
    """工具合同默认参数 + 本步覆盖；空参数合同返回空 dict。"""
    params = dict(declared.params)
    if step.verify is not None:
        params.update(dict(step.verify.params or {}))
    return params


def _trusted(spec: ToolSpec, name: str) -> bool:
    """观测来源是否可采信为合同证据；缺声明 = 不可采信（fail-closed）。"""
    return spec.observation_provenance.get(name) in TRUSTED_PROVENANCE


def _bad_params(postcondition: str, params: dict[str, Any]) -> str:
    allowed = POSTCONDITION_PARAMS.get(postcondition, frozenset())
    unknown = sorted(set(params) - allowed)
    if unknown:
        return f"postcondition_bad_params: {postcondition} 不接受参数 {unknown}"
    if postcondition == "observation_present":
        name = params.get("name")
        if not isinstance(name, str) or not name:
            return "postcondition_bad_params: observation_present 需要 name"
    return ""


def _eval_exit_code_zero(spec: ToolSpec, observations: dict[str, Any]) -> tuple[bool, str]:
    if "exit_code" not in spec.observations or not _trusted(spec, "exit_code"):
        return False, "evidence_missing: exit_code 未声明或来源不可采信"
    value = observations.get("exit_code")
    if isinstance(value, bool) or not isinstance(value, int):
        return False, "evidence_missing: exit_code 不是整数进程事实"
    return value == 0, f"exit_code -> {value}"


def _eval_observation_present(spec: ToolSpec, observations: dict[str, Any], params: dict[str, Any]) -> tuple[bool, str]:
    name = params.get("name")
    assert isinstance(name, str)  # noqa: S101 - _bad_params 已保证
    if name not in spec.observations:
        return False, f"evidence_missing: 工具未声明观测 {name!r}"
    if not _trusted(spec, name):
        return False, f"evidence_missing: 观测 {name!r} 的来源不可采信"
    if name not in observations:
        return False, f"evidence_missing: 观测 {name!r} 不存在"
    return True, f"{name} present"


def _eval_schema_valid(spec: ToolSpec, observations: dict[str, Any]) -> tuple[bool, str]:
    schema = spec.observations_schema
    if not isinstance(schema, dict):
        return False, "evidence_missing: 工具没有声明 observations_schema"
    try:
        jsonschema.validate(instance=observations, schema=schema)
    except ValidationError as exc:
        path = ".".join(str(part) for part in exc.absolute_path) or "observations"
        return False, f"schema_invalid: {path}: {exc.message}"
    except SchemaError as exc:  # 工具作者的 schema 本身非法 = 合同不可用
        return False, f"schema_invalid: schema 非法：{exc.message}"
    return True, "observations match observations_schema"


def _eval_read_back_matches(spec: ToolSpec, observations: dict[str, Any]) -> tuple[bool, str]:
    if spec.read_back is None:
        return False, "evidence_missing: 工具没有声明 read_back"
    if READ_BACK_OBSERVATION not in observations:
        return False, "evidence_missing: 没有读到 completion_matched（读回无法判定）"
    matched = observations.get(READ_BACK_OBSERVATION) is True
    return matched, f"completion_matched -> {observations.get(READ_BACK_OBSERVATION)!r}"


class Verifier:
    """纯函数式：只读 `StepOutcome.observations` 与工具合同，不写事件、不调工具。"""

    def verify(self, step: Step, outcome: StepOutcome, spec: ToolSpec | None = None) -> VerifyOutcome:
        verify = step.verify
        if verify is None:
            return self._execution_only(outcome)

        postcondition = verify.postcondition
        if not isinstance(postcondition, str) or not postcondition:
            return _failed(str(postcondition), "unknown_postcondition: 空的 postcondition")
        if spec is None:
            return _failed(postcondition, "unknown_postcondition: 没有可用的工具合同")
        declared = _declared(spec, postcondition)
        if declared is None:
            return _failed(
                postcondition,
                f"unknown_postcondition: {postcondition!r} 不在工具 {spec.name!r} 的合同里",
            )

        params = _params_of(step, declared)
        problem = _bad_params(postcondition, params)
        if problem:
            return _failed(postcondition, problem)

        if not outcome.ok:
            return VerifyOutcome(
                passed=False,
                checks=(_check(postcondition, False, "工具执行失败，后置条件未求值"),),
                reason=f"tool_failed: {outcome.error_code or 'unknown'}",
                verification=VerificationKind.CONTRACT.value,
                postcondition=postcondition,
            )

        observations = dict(outcome.observations or {})
        passed, detail = self._evaluate(spec, postcondition, observations, params)
        return VerifyOutcome(
            passed=passed,
            checks=(_check(postcondition, passed, detail),),
            reason="" if passed else f"postcondition_failed: {postcondition}: {detail}",
            verification=VerificationKind.CONTRACT.value,
            postcondition=postcondition,
        )

    @staticmethod
    def _execution_only(outcome: StepOutcome) -> VerifyOutcome:
        """没有合同后置条件：只确认工具执行成功，不造一条假检查。"""
        if not outcome.ok:
            return VerifyOutcome(
                passed=False,
                checks=(),
                reason=f"execution_failed: {outcome.error_code or 'unknown'}",
                verification=VerificationKind.EXECUTION_ONLY.value,
            )
        return VerifyOutcome(
            passed=True,
            checks=(),
            reason="",
            verification=VerificationKind.EXECUTION_ONLY.value,
        )

    @staticmethod
    def _evaluate(
        spec: ToolSpec,
        postcondition: str,
        observations: dict[str, Any],
        params: dict[str, Any],
    ) -> tuple[bool, str]:
        if postcondition == "exit_code_zero":
            return _eval_exit_code_zero(spec, observations)
        if postcondition == "observation_present":
            return _eval_observation_present(spec, observations, params)
        if postcondition == "schema_valid":
            return _eval_schema_valid(spec, observations)
        if postcondition == "read_back_matches":
            return _eval_read_back_matches(spec, observations)
        # 不可达：plancheck 与 _declared 都只放 _ALLOWED_PARAMS 里的 id。
        return False, f"unknown_postcondition: {postcondition!r} -> {_short(params)}"
