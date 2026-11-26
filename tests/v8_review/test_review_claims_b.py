r"""第二轮评审 · 主结论缺陷复现（B 组）。

覆盖 RVW-30/RVW-31：终态投影分叉、失效后陈旧证据（RVW-32 已随 D-047 退役）。
"""

from __future__ import annotations
from tests.support import with_tool

from jagent.app.runner import RunnerDeps

from jagent.app.runner import Runner
from jagent.contracts import (
    Budget,
    EventType,
    Idempotency,
    Plan,
    SideEffect,
    Step,
    ToolResult,
    ToolSpec,
    plan_to_dict,
)
from jagent.harness.artifacts import ArtifactStore
from jagent.harness.executor import Executor
from jagent.harness.fold import fold
from jagent.harness.human import HumanCenter
from jagent.harness.registry import ToolRegistry
from jagent.harness.repair import HeuristicRepairer
from jagent.harness.report import Reporter
from jagent.harness.verify import Verifier

from .conftest import start_run


def _probe_runner(harness, *, ok: bool, error_code: str | None = None) -> Runner:
    spec = ToolSpec(
        name="probe",
        version="1",
        args_schema={"type": "object", "properties": {}},
        side_effect=SideEffect.NONE,
        idempotency=Idempotency.NATURAL,
        observations=("ok",),
    )

    def run_step(args, workspace, timeout):
        return ToolResult(ok=ok, data={"ok": ok}, error_code=error_code)

    registry = ToolRegistry()
    registry = with_tool(registry, spec, run_step)
    return Runner(
        deps=RunnerDeps(
            writer=harness.writer,
            executor=Executor(
                registry,
                ArtifactStore(harness.root / "artifacts"),
                harness.writer,
                workspace=harness.ws,
            ),
            verifier=Verifier(),
            repairer=HeuristicRepairer(),
            reporter=Reporter(),
            human=HumanCenter(harness.writer),
            budget=Budget(),
            registry=registry,
        ),
    )


# --------------------------------------------------------------------------- #
# RVW-30 终态 run 的内存投影被直接改写，与重放分叉
# --------------------------------------------------------------------------- #


def test_drive_on_terminal_run_does_not_mutate_fail_reason(harness) -> None:
    runner = _probe_runner(harness, ok=False, error_code="not_found")
    plan = Plan(steps=(Step(id="s1", tool="probe", verify=None),))

    first = runner.start_and_run(plan)
    assert first.status == "failed"
    run_id = first.run_id
    replayed_before = fold(harness.events()).runs[run_id].fail_reason

    runner.drive(run_id)

    live = harness.world.runs[run_id].fail_reason
    replayed_after = fold(harness.events()).runs[run_id].fail_reason
    assert live == replayed_after == replayed_before, f"内存 fail_reason={live!r} 与重放 {replayed_after!r} 分叉"


# --------------------------------------------------------------------------- #
# RVW-31 失效步骤残留旧证据
# --------------------------------------------------------------------------- #


def test_invalidated_step_drops_its_old_evidence(harness) -> None:
    plan = Plan(steps=(Step(id="s1", tool="probe"),))
    start_run(harness.writer, "r_stale", plan=plan)
    emit = harness.writer.emit

    emit(
        EventType.STEP_STATE_CHANGED,
        {"step_id": "s1", "from": "pending", "to": "running", "reason": "start"},
        run_id="r_stale",
        step_id="s1",
    )
    emit(
        EventType.STEP_STARTED, {"step_id": "s1", "attempt": 1, "idempotency_key": "k1"}, run_id="r_stale", step_id="s1"
    )
    emit(
        EventType.STEP_FINISHED,
        {"step_id": "s1", "status": "ok", "artifact_refs": ("a1",)},
        run_id="r_stale",
        step_id="s1",
    )
    emit(
        EventType.STEP_VERIFIED,
        {"step_id": "s1", "result": "fail", "checks": (), "verification": "execution_only"},
        run_id="r_stale",
        step_id="s1",
    )

    stale = harness.world.runs["r_stale"].steps["s1"]

    assert stale.evidence_seqs, "前置条件：这一步本来有证据"

    emit(
        EventType.PLAN_AMENDED,
        {
            "plan": plan_to_dict(plan),
            "plan_hash": "amended",
            "version": 2,
            "reason": "assertion_repair",
            "invalidated": ["s1"],
        },
        run_id="r_stale",
        step_id="s1",
    )

    assert stale.evidence_seqs == (), (
        f"步骤被作废后仍带着旧证据序号 {stale.evidence_seqs}，会进入 Result.steps 与 delivery.grounds"
    )
