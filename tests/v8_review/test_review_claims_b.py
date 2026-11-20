r"""第二轮评审 · 主结论缺陷复现（B 组）。

对应 RVW-30…RVW-32：终态投影分叉、失效后陈旧证据、每个通过步骤全量指纹。
"""

from __future__ import annotations

from jagent.app.runner import RunnerDeps
import pytest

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
    Verify,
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
    registry.add(spec, run_step)
    return Runner(
        deps=RunnerDeps(writer=harness.writer,
        executor=Executor(
            registry, ArtifactStore(harness.root / "artifacts"), harness.writer,
            workspace=harness.ws,
        ),
        verifier=Verifier(),
        repairer=HeuristicRepairer(),
        reporter=Reporter(),
        human=HumanCenter(harness.writer),
        budget=Budget(),
        registry=registry),
    )


# --------------------------------------------------------------------------- #
# RVW-30 终态 run 的内存投影被直接改写，与重放分叉
# --------------------------------------------------------------------------- #


@pytest.mark.known_bug(
    id="RVW-30",
    reason="_fail 先改 run.fail_reason 再发被终态守卫拒绝的事件；终态 run 的 drive 守卫藏在 plan is None 分支里",
)
def test_drive_on_terminal_run_does_not_mutate_fail_reason(harness) -> None:
    runner = _probe_runner(harness, ok=False, error_code="not_found")
    plan = Plan(steps=(Step(id="s1", tool="probe", verify=Verify("ok == True", needs=("ok",))),))

    first = runner.start_and_run(plan)
    assert first.status == "failed"
    run_id = first.run_id
    replayed_before = fold(harness.events()).runs[run_id].fail_reason

    runner.drive(run_id)

    live = harness.world.runs[run_id].fail_reason
    replayed_after = fold(harness.events()).runs[run_id].fail_reason
    assert live == replayed_after == replayed_before, (
        f"内存 fail_reason={live!r} 与重放 {replayed_after!r} 分叉"
    )


# --------------------------------------------------------------------------- #
# RVW-31 失效步骤残留旧证据
# --------------------------------------------------------------------------- #


@pytest.mark.known_bug(
    id="RVW-31",
    reason="_plan_amended 只重置 status/invalidated_by；evidence_seqs 只增不清，旧证据进入 Result 与 grounds",
)
def test_invalidated_step_drops_its_old_evidence(harness) -> None:
    plan = Plan(steps=(Step(id="s1", tool="probe"),))
    start_run(harness.writer, "r_stale", plan=plan)
    emit = harness.writer.emit

    emit(EventType.STEP_STATE_CHANGED,
         {"step_id": "s1", "from": "pending", "to": "running", "reason": "start"},
         run_id="r_stale", step_id="s1")
    emit(EventType.STEP_STARTED,
         {"step_id": "s1", "attempt": 1, "idempotency_key": "k1"},
         run_id="r_stale", step_id="s1")
    emit(EventType.STEP_FINISHED,
         {"step_id": "s1", "status": "ok", "artifact_refs": ("a1",)},
         run_id="r_stale", step_id="s1")
    emit(EventType.STEP_VERIFIED,
         {"step_id": "s1", "result": "fail", "checks": ()},
         run_id="r_stale", step_id="s1")

    stale = harness.world.runs["r_stale"].steps["s1"]

    assert stale.evidence_seqs, "前置条件：这一步本来有证据"

    emit(EventType.PLAN_AMENDED,
         {
             "plan": plan_to_dict(plan),
             "plan_hash": "amended",
             "version": 2,
             "reason": "assertion_repair",
             "invalidated": ["s1"],
         },
         run_id="r_stale", step_id="s1")

    assert stale.evidence_seqs == (), (
        f"步骤被作废后仍带着旧证据序号 {stale.evidence_seqs}，会进入 Result.steps 与 delivery.grounds"
    )


# --------------------------------------------------------------------------- #
# RVW-32 每个通过步骤都全量采样 workspace
# --------------------------------------------------------------------------- #


@pytest.mark.known_bug(
    id="RVW-32",
    reason="_settle 对每个 passed 步骤无条件调 _snapshot；snapshot_workspace 哈希至多 2000 文件，代价=步数×文件数",
)
def test_workspace_is_not_fingerprinted_after_every_passed_step(harness, monkeypatch) -> None:
    import jagent.app.runner as runner_module
    from types import SimpleNamespace

    calls: list[object] = []

    def counting_snapshot(workspace):
        calls.append(workspace)
        return SimpleNamespace(fp_hash="h")

    monkeypatch.setattr(runner_module, "snapshot_workspace", counting_snapshot)

    runner = _probe_runner(harness, ok=True)
    plan = Plan(steps=(
        Step(id="s1", tool="probe", verify=Verify("ok == True", needs=("ok",))),
        Step(id="s2", tool="probe", verify=Verify("ok == True", needs=("ok",))),
    ))

    outcome = runner.start_and_run(plan)
    assert outcome.status == "completed", "前置条件：两步都要通过"

    assert len(calls) <= 1, (
        f"一个两步 run 采了 {len(calls)} 次 workspace 指纹（启动 1 次 + 每步 1 次）"
    )
