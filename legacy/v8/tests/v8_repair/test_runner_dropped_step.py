"""B02 · 修复计划删步：runner 完成判断、E19 资格与报告都按当前计划走。

修复前：LLM/脚本修复给出的新计划少了某一步，fold 只加不删，幽灵 StepState
让 _finish 报 unfinished、_e19_eligible 判“没走完”、报告多出一步。
"""

from __future__ import annotations

from types import SimpleNamespace

from jagent.contracts import EventType, Plan, Step, StepStatus, Verify, plan_to_dict
from jagent.harness.repair import CallableRepairer
from jagent.harness.statemachine import RunStatus
from tests.v8_repair.support import build_probe_app, fixed_plan


def _two_step_plan(*, then=None) -> Plan:
    return Plan(
        steps=(
            Step(id="s1", tool="probe", args={"value": 1, "expected": 2}, verify=Verify("schema_valid")),
            Step(
                id="s2",
                tool="probe",
                args={"value": 2, "expected": 2},
                verify=Verify("schema_valid"),
                depends_on=("s1",),
            ),
        ),
        then=then,
    )


def test_repair_that_drops_a_step_still_completes_the_run(tmp_path) -> None:
    """Given 两步计划首步失败，When 修复计划只保留修好的首步，
    Then run 正常 completed，报告里没有被删步的 unfinished 假象。"""

    app, _calls = build_probe_app(tmp_path / "app", repairer=CallableRepairer(lambda **_: fixed_plan()))
    try:
        outcome = app.runner.start_and_run(_two_step_plan())

        assert outcome.status == "completed", outcome.reason
        run = app.world.runs[outcome.run_id]
        assert set(run.steps) == {"s1"}
        assert [e for e in app.store.read() if e.type is EventType.RUN_FAILED] == []
        assert [
            e for e in app.store.read() if e.type is EventType.REPORT_RENDERED and "unfinished:s2" in str(e.payload)
        ] == []
    finally:
        app.close()


def test_e19_eligible_after_a_dropped_pending_step(tmp_path) -> None:
    """Given gather 计划里下游步因修复被删，When run 到终态，
    Then E19 的“所有步 settled”按当前计划判断，建议不再被幽灵步压制。"""

    app, _calls = build_probe_app(tmp_path / "app", repairer=CallableRepairer(lambda **_: fixed_plan()))
    try:
        plan = _two_step_plan(then="advice")
        run_id = "run_drop"
        app.writer.emit(
            EventType.RUN_STARTED,
            {"run_id": run_id, "kind": "gather", "env": {"git_commit": "t", "config_hash": "t"}},
            run_id=run_id,
        )
        app.writer.emit(
            EventType.PLAN_FROZEN,
            {"plan": plan_to_dict(plan), "plan_hash": plan.hash(), "version": 1},
            run_id=run_id,
        )
        amended = plan_from_one_step(plan)
        app.writer.emit(
            EventType.PLAN_AMENDED,
            {
                "plan": plan_to_dict(amended),
                "plan_hash": amended.hash(),
                "version": amended.version,
                "reason": "assertion_repair",
                "invalidated": [],
            },
            run_id=run_id,
        )
        app.writer.emit(
            EventType.STEP_STATE_CHANGED,
            {"step_id": "s1", "from": "pending", "to": "running", "reason": "test"},
            run_id=run_id,
            step_id="s1",
        )
        app.writer.emit(
            EventType.STEP_STATE_CHANGED,
            {"step_id": "s1", "from": "running", "to": "passed", "reason": "test"},
            run_id=run_id,
            step_id="s1",
        )
        app.writer.emit(
            EventType.RUN_COMPLETED,
            {"result": {"run_id": run_id, "verdict": "completed", "summary": "done"}},
            run_id=run_id,
        )

        outcome = SimpleNamespace(run_id=run_id, status="completed", result=None)
        assert app.session._e19_eligible(outcome) is True

        result = app.session.runner.reporter.render(app.world.runs[run_id], status_override=RunStatus.COMPLETED)
        assert [step.id for step in result.steps] == ["s1"]
    finally:
        app.close()


def test_e19_eligible_with_legitimately_skipped_optional_step(tmp_path) -> None:
    """Given gather 计划里非必需 gated 步被人合法跳过（SKIPPED），
    When run 走到 completed，Then E19 资格与 _finish 的完成判据一致。"""

    app, _calls = build_probe_app(tmp_path / "app", repairer=CallableRepairer(lambda **_: None))
    try:
        plan = Plan(
            steps=(
                Step(id="s1", tool="probe", args={"value": 1, "expected": 1}, verify=Verify("schema_valid")),
                Step(
                    id="s2",
                    tool="probe",
                    args={"value": 1, "expected": 1},
                    verify=Verify("schema_valid"),
                    required=False,
                ),
            ),
            then="advice",
        )
        run_id = "run_skip"
        app.writer.emit(
            EventType.RUN_STARTED,
            {"run_id": run_id, "kind": "gather", "env": {"git_commit": "t", "config_hash": "t"}},
            run_id=run_id,
        )
        app.writer.emit(
            EventType.PLAN_FROZEN,
            {"plan": plan_to_dict(plan), "plan_hash": plan.hash(), "version": 1},
            run_id=run_id,
        )
        app.writer.step_to(run_id, "s1", StepStatus.RUNNING, "start")
        app.writer.step_to(run_id, "s1", StepStatus.PASSED, "verification_passed")
        app.writer.step_to(run_id, "s2", StepStatus.SKIPPED, "rejected_by_human")
        app.writer.emit(
            EventType.RUN_COMPLETED,
            {"result": {"run_id": run_id, "verdict": "completed", "summary": "done"}},
            run_id=run_id,
        )

        outcome = SimpleNamespace(run_id=run_id, status="completed", result=None)
        assert app.session._e19_eligible(outcome) is True
    finally:
        app.close()


def test_e19_not_eligible_with_required_step_skipped(tmp_path) -> None:
    """必需步被人跳过时 run 失败，即使所有步 settled 也不能合成证据建议。"""
    app, _calls = build_probe_app(tmp_path / "app", repairer=CallableRepairer(lambda **_: None))
    try:
        plan = Plan(
            steps=(Step(id="s1", tool="probe", args={"value": 1, "expected": 1}, verify=Verify("schema_valid")),),
            then="advice",
        )
        run_id = "run_skip_required"
        app.writer.emit(
            EventType.RUN_STARTED,
            {"run_id": run_id, "kind": "gather", "env": {"git_commit": "t", "config_hash": "t"}},
            run_id=run_id,
        )
        app.writer.emit(
            EventType.PLAN_FROZEN,
            {"plan": plan_to_dict(plan), "plan_hash": plan.hash(), "version": 1},
            run_id=run_id,
        )
        app.writer.step_to(run_id, "s1", StepStatus.SKIPPED, "rejected_by_human")
        app.writer.emit(EventType.RUN_FAILED, {"reason": "rejected_by_human:s1"}, run_id=run_id)

        outcome = SimpleNamespace(run_id=run_id, status="failed", result=None)
        assert app.session._e19_eligible(outcome) is False
    finally:
        app.close()


def plan_from_one_step(plan: Plan) -> Plan:
    import dataclasses

    return dataclasses.replace(plan, steps=(plan.steps[0],), version=2)
