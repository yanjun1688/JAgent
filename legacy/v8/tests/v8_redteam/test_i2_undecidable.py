"""I2 · 判不了 ≠ 通过：合同求值失败时，run 不能变成 completed（D-062 形状）。

规格依据：
- §4.8「判定由代码做 ... 求值不了按 fail 处理，理由写明」；
- D-062：验证只认工具合同里的通用后置条件；schema 非法、观测缺失、
  未知后置条件都必须 fail，不能把异常或"不知道"漂白成完成。

旧 `verify.expr` 的 TypeError / ValueError / 语法错误用例随表达式求值一起删除；
这里覆盖合同版的"判不了"路径。
"""

from __future__ import annotations

from jagent.contracts import (
    EventType,
    FailureClass,
    Plan,
    PostconditionSpec,
    Provenance,
    Step,
    StepOutcome,
    ToolSpec,
    Verify,
)
from jagent.harness.verify import Verifier


def _schema_spec(schema: dict) -> ToolSpec:
    return ToolSpec(
        name="probe",
        version="1",
        args_schema={},
        observations=("ok", "content"),
        observation_provenance={"content": Provenance.DATA},
        observations_schema=schema,
        postconditions=(PostconditionSpec("schema_valid"),),
    )


def _verify(spec: ToolSpec, observations: dict):
    step = Step(id="s", tool="probe", verify=Verify("schema_valid"))
    return Verifier().verify(step, StepOutcome(ok=True, observations=observations), spec)


def test_schema_mismatch_is_fail() -> None:
    outcome = _verify(
        _schema_spec({"type": "object", "properties": {"content": {"type": "integer"}}}), {"content": "abc"}
    )

    assert outcome.passed is False
    assert outcome.reason.startswith("postcondition_failed")
    assert "schema_invalid" in outcome.reason
    assert outcome.checks[0]["passed"] is False


def test_missing_schema_is_fail() -> None:
    spec = ToolSpec(
        name="probe",
        version="1",
        args_schema={},
        observations=("ok", "content"),
        postconditions=(PostconditionSpec("schema_valid"),),
    )
    step = Step(id="s", tool="probe", verify=Verify("schema_valid"))
    outcome = Verifier().verify(step, StepOutcome(ok=True, observations={"content": "x"}), spec)

    assert outcome.passed is False
    assert "evidence_missing" in outcome.reason


def test_invalid_tool_schema_is_fail_not_crash() -> None:
    # 工具作者写坏 schema = 合同不可用；必须收敛成 fail，不能把 run 循环炸掉。
    outcome = _verify(_schema_spec({"type": "not-a-json-type"}), {"content": "x"})

    assert isinstance(outcome.passed, bool)
    assert outcome.passed is False
    assert outcome.reason.startswith("postcondition_failed")


def test_unknown_postcondition_id_is_fail() -> None:
    spec = ToolSpec(
        name="probe",
        version="1",
        args_schema={},
        observations=("ok",),
        postconditions=(PostconditionSpec("not_a_v1_predicate"),),
    )
    step = Step(id="s", tool="probe", verify=Verify("not_a_v1_predicate"))
    outcome = Verifier().verify(step, StepOutcome(ok=True), spec)

    assert outcome.passed is False
    assert "unknown_postcondition" in outcome.reason


def test_runner_does_not_complete_an_undecidable_step(harness, make_runner) -> None:
    """端到端：工具成功 + schema 合同失败 → run failed，且分类为 assertion。"""

    from tests.v8_redteam.conftest import probe_tool

    spec, fn, _calls = probe_tool(
        name="probe",
        data={"content": "not-a-number"},
        observations=("ok", "content"),
        postconditions=(PostconditionSpec("schema_valid"),),
        provenance={"content": Provenance.DATA},
    )
    # schema 只接受整数；工具返回字符串 → 合同失败（不是工具失败）。
    spec = ToolSpec(
        name=spec.name,
        version=spec.version,
        args_schema=spec.args_schema,
        observations=spec.observations,
        observation_provenance=spec.observation_provenance,
        observations_schema={"type": "object", "properties": {"content": {"type": "integer"}}},
        postconditions=spec.postconditions,
        timeout_s=spec.timeout_s,
    )
    runner = make_runner(harness, tools=[(spec, fn)])
    plan = Plan(steps=(Step(id="parse", tool="probe", verify=Verify("schema_valid")),))

    outcome = runner.start_and_run(plan)

    assert outcome.status == "failed"
    assert harness.world.runs[outcome.run_id].status == "failed"
    assert not harness.of_type(EventType.RUN_COMPLETED)
    verified = harness.of_type(EventType.STEP_VERIFIED)[-1]
    assert verified.payload["result"] == "fail"
    classified = harness.of_type(EventType.FAILURE_CLASSIFIED)[-1]
    assert classified.payload["class"] == FailureClass.ASSERTION.value
    assert outcome.result is not None
    assert outcome.result.verdict.value == "failed"
