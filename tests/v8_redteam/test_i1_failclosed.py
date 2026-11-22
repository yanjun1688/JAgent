"""I1 · fail-closed：合同判不了必须判 fail，不能默认通过（D-062 形状）。

规格依据：
- docs/jagent-v8-architecture.md §4.8「求值不了（缺字段）按 fail 处理，理由写明
  evidence_missing，交失败分类器，不静默放过」；
- D-062：验证只认工具合同里的通用后置条件；没有后置条件才是 execution_only。

旧的 `verify.expr` 表达式已随 D-062 删除；这里改成"合同要求的观测缺失 / 来源
不可采信 / 后置条件不在合同里"三类 fail-closed 证据。
"""

from __future__ import annotations

from jagent.contracts import (
    EventType,
    Plan,
    PostconditionSpec,
    Provenance,
    ReadBackKind,
    ReadBackSpec,
    Step,
    StepOutcome,
    ToolSpec,
    Verify,
)
from jagent.harness.verify import Verifier


def _spec(*, observations: tuple[str, ...] = ("ok", "content"), name: str = "content") -> ToolSpec:
    return ToolSpec(
        name="probe",
        version="1",
        args_schema={},
        observations=observations,
        observation_provenance={item: Provenance.DATA for item in observations if item != "ok"},
        postconditions=(PostconditionSpec("observation_present", {"name": name}),),
    )


def _verify(observations: dict, *, spec: ToolSpec | None = None):
    step = Step(id="s", tool="probe", verify=Verify("observation_present"))
    return Verifier().verify(step, StepOutcome(ok=True, observations=observations), spec or _spec())


def test_declared_observation_missing_is_fail_not_pass() -> None:
    outcome = _verify({})

    assert outcome.passed is False
    assert "evidence_missing" in outcome.reason
    assert "content" in outcome.reason
    assert outcome.checks and outcome.checks[0]["passed"] is False


def test_unprovenanced_observation_cannot_be_contract_evidence() -> None:
    spec = ToolSpec(
        name="probe",
        version="1",
        args_schema={},
        observations=("ok", "content"),
        postconditions=(PostconditionSpec("observation_present", {"name": "content"}),),
    )
    outcome = _verify({"content": "x"}, spec=spec)

    assert outcome.passed is False
    assert "evidence_missing" in outcome.reason


def test_extra_observation_does_not_satisfy_the_contract() -> None:
    outcome = _verify({"other": "x", "ok": True})

    assert outcome.passed is False
    assert "content" in outcome.reason


def test_contract_failing_predicate_is_fail() -> None:
    """exit_code_zero 是通用谓词：退出码 3 必须判 fail（不再有任意表达式）。"""
    spec = ToolSpec(
        name="probe",
        version="1",
        args_schema={},
        observations=("ok", "exit_code"),
        observation_provenance={"exit_code": Provenance.PROCESS},
        postconditions=(PostconditionSpec("exit_code_zero"),),
    )
    step = Step(id="s", tool="probe", verify=Verify("exit_code_zero"))
    outcome = Verifier().verify(step, StepOutcome(ok=True, observations={"exit_code": 3}), spec)

    assert outcome.passed is False
    assert outcome.reason.startswith("postcondition_failed")
    assert outcome.checks[0]["passed"] is False


def test_read_back_without_observation_fails_closed() -> None:
    spec = ToolSpec(
        name="probe",
        version="1",
        args_schema={},
        observations=("ok", "path"),
        read_back=ReadBackSpec(ReadBackKind.PATH_ABSENT, path_arg="path"),
        postconditions=(PostconditionSpec("read_back_matches"),),
    )
    step = Step(id="s", tool="probe", verify=Verify("read_back_matches"))
    outcome = Verifier().verify(step, StepOutcome(ok=True), spec)

    assert outcome.passed is False
    assert "completion_matched" in outcome.reason


def test_missing_evidence_cannot_reach_completed_end_to_end(harness, make_runner) -> None:
    """端到端：工具成功、但合同要的观测没有 → run 必须是 failed。"""

    from tests.v8_redteam.conftest import probe_tool

    spec, fn, _calls = probe_tool(
        name="probe",
        data={"other": 1},
        observations=("ok", "content"),
        postconditions=(PostconditionSpec("observation_present", {"name": "content"}),),
        provenance={"content": Provenance.DATA},
    )
    runner = make_runner(harness, tools=[(spec, fn)])
    plan = Plan(
        steps=(
            Step(
                id="read",
                tool="probe",
                verify=Verify("observation_present"),
            ),
        )
    )

    outcome = runner.start_and_run(plan)

    assert outcome.status == "failed"
    assert harness.world.runs[outcome.run_id].status == "failed"
    verified = harness.of_type(EventType.STEP_VERIFIED)
    assert verified, "step.verified 必须存在，否则无从解释为什么失败"
    assert verified[-1].payload["result"] == "fail"
    assert "evidence_missing" in verified[-1].payload["reason"]
    assert not harness.of_type(EventType.RUN_COMPLETED)


def test_unknown_postcondition_is_fail() -> None:
    """后置条件不在工具合同里 → fail，不猜。"""
    spec = _spec()
    step = Step(id="s", tool="probe", verify=Verify("schema_valid"))
    outcome = Verifier().verify(step, StepOutcome(ok=True, observations={"content": "x"}), spec)

    assert outcome.passed is False
    assert outcome.reason.startswith("unknown_postcondition")
