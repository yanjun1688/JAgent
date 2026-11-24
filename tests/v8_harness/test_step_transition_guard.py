"""B09 · step 状态不能被裸事件改乱（G-07）。

`step.started` 等事件由 executor 用普通 emit 写出，fold 收到时会直接改 status，
从不查 STEP_TRANSITIONS。已通过步骤被一条迟到/重复的"开始"改回运行中后，
下游步骤被卡住、报告与 run 列表打架、恢复逻辑误判 in-doubt。

修法不动状态机表：只在 fold 三个改状态的地方判断"当前状态是否允许改"；
不允许只记 diagnostic，不改状态。工具真跑过的事实照常记录。
"""

from __future__ import annotations

from jagent.contracts import EventType, Plan, Step, StepStatus, plan_to_dict
from jagent.harness.fold import fold

from .conftest import RUN_ID, Harness


def _seed(harness: Harness, step_id: str = "s1") -> None:
    harness.writer.emit(
        EventType.RUN_STARTED,
        {"run_id": RUN_ID, "kind": "execute", "env": {"git_commit": "t", "config_hash": "t"}},
        run_id=RUN_ID,
    )
    harness.writer.emit(
        EventType.PLAN_FROZEN,
        {
            "plan": plan_to_dict(Plan(steps=(Step(id=step_id, tool="probe", verify=None),))),
            "plan_hash": "frozen",
            "version": 1,
        },
        run_id=RUN_ID,
    )
    harness.writer.step_to(RUN_ID, step_id, "running", "start")


def test_late_step_started_cannot_resurrect_a_passed_step(harness: Harness) -> None:
    _seed(harness)
    harness.writer.step_to(RUN_ID, "s1", "passed", "done")

    started = harness.writer.emit(
        EventType.STEP_STARTED,
        {"step_id": "s1", "attempt": 2, "idempotency_key": "k2"},
        run_id=RUN_ID,
        step_id="s1",
    )

    state = harness.world.runs[RUN_ID].steps["s1"]
    assert state.status == StepStatus.PASSED
    assert any("passed→running" in line for line in harness.world.diagnostics)
    assert state.attempts == 2 and state.idempotency_key == "k2" and state.started_seq == started.seq

    replayed = fold(harness.events())
    assert replayed.runs[RUN_ID].steps["s1"].status == StepStatus.PASSED
    assert replayed.fingerprint() == fold(harness.events()).fingerprint()


def test_forged_state_changed_cannot_resurrect_a_passed_step(harness: Harness) -> None:
    _seed(harness)
    harness.writer.step_to(RUN_ID, "s1", "passed", "done")

    harness.writer.emit(
        EventType.STEP_STATE_CHANGED,
        {"step_id": "s1", "from": "passed", "to": "running", "reason": "forged"},
        run_id=RUN_ID,
        step_id="s1",
    )

    assert harness.world.runs[RUN_ID].steps["s1"].status == StepStatus.PASSED
    assert any("passed→running" in line for line in harness.world.diagnostics)


def test_step_started_on_a_skipped_step_is_ignored(harness: Harness) -> None:
    harness.writer.emit(
        EventType.RUN_STARTED,
        {"run_id": RUN_ID, "kind": "execute", "env": {"git_commit": "t", "config_hash": "t"}},
        run_id=RUN_ID,
    )
    harness.writer.step_to(RUN_ID, "s1", "skipped", "pruned")

    harness.writer.emit(
        EventType.STEP_STARTED,
        {"step_id": "s1", "attempt": 1, "idempotency_key": "k1"},
        run_id=RUN_ID,
        step_id="s1",
    )

    assert harness.world.runs[RUN_ID].steps["s1"].status == StepStatus.SKIPPED
    assert any("skipped→running" in line for line in harness.world.diagnostics)


def test_legitimate_step_started_reaffirmation_has_no_diagnostic(harness: Harness) -> None:
    _seed(harness)

    harness.writer.emit(
        EventType.STEP_STARTED,
        {"step_id": "s1", "attempt": 1, "idempotency_key": "same"},
        run_id=RUN_ID,
        step_id="s1",
    )

    assert harness.world.runs[RUN_ID].steps["s1"].status == StepStatus.RUNNING
    assert harness.world.diagnostics == []


def test_invalidation_applies_to_running_and_passed_but_not_skipped(harness: Harness) -> None:
    _seed(harness)

    harness.writer.emit(
        EventType.STEP_INVALIDATED,
        {"step_id": "s1", "reason": "in_doubt"},
        run_id=RUN_ID,
        step_id="s1",
    )
    assert harness.world.runs[RUN_ID].steps["s1"].status == StepStatus.STALE

    harness.writer.step_to(RUN_ID, "s1", "pending", "retry")
    harness.writer.step_to(RUN_ID, "s1", "running", "start")
    harness.writer.step_to(RUN_ID, "s1", "passed", "done")
    harness.writer.emit(
        EventType.STEP_INVALIDATED,
        {"step_id": "s1", "reason": "drift"},
        run_id=RUN_ID,
        step_id="s1",
    )
    assert harness.world.runs[RUN_ID].steps["s1"].status == StepStatus.STALE, "漂移失效必须能把 passed 标 stale"

    harness.writer.step_to(RUN_ID, "s1", "pending", "retry")
    harness.writer.step_to(RUN_ID, "s1", "skipped", "pruned")
    harness.writer.emit(
        EventType.STEP_INVALIDATED,
        {"step_id": "s1", "reason": "late"},
        run_id=RUN_ID,
        step_id="s1",
    )
    assert harness.world.runs[RUN_ID].steps["s1"].status == StepStatus.SKIPPED
    assert any("skipped→stale" in line for line in harness.world.diagnostics)
