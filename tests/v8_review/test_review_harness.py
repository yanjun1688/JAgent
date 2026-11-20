r"""评审发现 · harness 层缺陷复现。

对应审查报告的 Major：Writer.run_to 死代码、终态守卫读未加锁投影、
审批 token 非原子、plan.amended 绕过状态机 + replay 抛错、fingerprint 漏字段、
repair 缩短 timeout、snapshot_runs 不是快照。

并发类用例用 ``threading.Barrier`` 在"检查完成之后、写入完成之后"强行制造
交错，避免靠 sleep 碰运气——失败是可复现的，不是偶发的。
"""

from __future__ import annotations

import threading


from jagent.contracts import EventType, Plan, Step, plan_to_dict
from jagent.harness.fold import RunState, StepState, World, apply_event
from jagent.harness.human import HumanCenter
from jagent.harness.repair import HeuristicRepairer

from .conftest import raw_event, start_run


# --------------------------------------------------------------------------- #
# RVW-07 Writer.run_to：合法转移不落任何事件
# --------------------------------------------------------------------------- #


def test_run_to_emits_a_run_state_event(harness) -> None:
    start_run(harness.writer, "r1")
    assert harness.world.runs["r1"].status == "running"

    harness.writer.run_to("r1", "completed", "manual completion")

    completed = harness.of_type(EventType.RUN_COMPLETED, run_id="r1")
    assert completed, "run_to 说自己做了转移，却没留下任何 RUN_COMPLETED 事实"


# --------------------------------------------------------------------------- #
# RVW-08 终态守卫基于未加锁的陈旧投影 → 两条终态事件
# --------------------------------------------------------------------------- #


def test_two_writers_cannot_both_commit_a_terminal_event(harness, monkeypatch) -> None:
    start_run(harness.writer, "r1")
    barrier = threading.Barrier(2, timeout=5)
    original_append = harness.store.append

    def append_with_rendezvous(drafts):
        events = original_append(drafts)
        barrier.wait()
        return events

    monkeypatch.setattr(harness.store, "append", append_with_rendezvous)

    results: list[str] = []

    def emit_completed() -> None:
        try:
            harness.writer.emit(
                EventType.RUN_COMPLETED, {"result": {"summary": "done"}}, run_id="r1"
            )
            results.append("ok")
        except Exception as exc:  # noqa: BLE001 - 记录线程 outcome 供断言
            results.append(type(exc).__name__)

    threads = [threading.Thread(target=emit_completed) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert results == ["ok", "ok"], f"两个写者没有都走到 append: {results}"
    completed = harness.of_type(EventType.RUN_COMPLETED, run_id="r1")
    assert len(completed) == 1, (
        f"同一终态 run 落了 {len(completed)} 条 RUN_COMPLETED（终态不是吸收态）"
    )


# --------------------------------------------------------------------------- #
# RVW-09 审批 token 不是原子的"一次性"
# --------------------------------------------------------------------------- #


def test_approval_token_is_atomic_one_time(harness, monkeypatch) -> None:
    start_run(harness.writer, "r1")
    human = HumanCenter(harness.writer)
    token = human.request("r1", "s1", "payload-hash")

    barrier = threading.Barrier(2, timeout=5)
    original_approval_of = human._approval_of

    def approval_of_with_rendezvous(run_id):
        approval = original_approval_of(run_id)
        barrier.wait()
        return approval

    monkeypatch.setattr(human, "_approval_of", approval_of_with_rendezvous)

    applied: list[bool] = []

    def resolve() -> None:
        applied.append(human.resolve("r1", token, "approve"))

    threads = [threading.Thread(target=resolve) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert applied.count(True) == 1, (
        f"同一个一次性 token 被应用了 {applied.count(True)} 次: {applied}"
    )


# --------------------------------------------------------------------------- #
# RVW-10 plan.amended 直接改 step 状态，绕过状态机与 Writer
# --------------------------------------------------------------------------- #


def test_plan_amended_invalidation_is_auditable_as_a_state_change(harness) -> None:
    start_run(harness.writer, "r1")
    plan = Plan(steps=(Step(id="s1", tool="probe"),))
    harness.world.runs["r1"].steps["s1"] = StepState(id="s1", status="passed")

    harness.writer.emit(
        EventType.PLAN_AMENDED,
        {
            "plan": plan_to_dict(plan),
            "plan_hash": "amended",
            "version": 2,
            "reason": "replanned",
            "invalidated": ["s1"],
        },
        run_id="r1",
        step_id="s1",
    )

    state_changes = harness.of_type(EventType.STEP_STATE_CHANGED, run_id="r1")
    assert any(
        event.payload.get("step_id") == "s1" and event.payload.get("to") == "stale"
        for event in state_changes
    ), "passed→pending 的失效没有任何 step.state_changed 审计痕迹"


# --------------------------------------------------------------------------- #
# RVW-11 plan.amended 缺 plan 的历史事件让 replay 抛异常
# --------------------------------------------------------------------------- #


def test_legacy_plan_amended_does_not_crash_replay(harness) -> None:
    start_run(harness.writer, "r1")

    apply_event(
        harness.world,
        raw_event(
            event_type=EventType.PLAN_AMENDED,
            payload={"plan_hash": "old", "version": 1, "invalidated": []},
            run_id="r1",
        ),
    )

    assert any("amended" in diagnostic for diagnostic in harness.world.diagnostics), (
        "畸形历史事件应记 diagnostic，而不是让重放崩溃"
    )


# --------------------------------------------------------------------------- #
# RVW-12 fingerprint 漏掉决策关键字段
# --------------------------------------------------------------------------- #


def test_fingerprint_reflects_recovery_decision_state() -> None:
    first, second = World(), World()
    for world, end_fp in ((first, "fp-a"), (second, "fp-b")):
        run = RunState(run_id="r1", kind="execute", status="running")
        run.steps["s1"] = StepState(id="s1", status="passed", end_fp=end_fp)
        world.runs["r1"] = run

    assert first.fingerprint() != second.fingerprint(), (
        "end_fp 不同却指纹相同——'重放等价'断言给了假保证"
    )


# --------------------------------------------------------------------------- #
# RVW-13 repair 会缩短已存在的长 timeout
# --------------------------------------------------------------------------- #


def test_repair_never_shortens_an_existing_timeout() -> None:
    plan = Plan(steps=(Step(id="s1", tool="shell.exec", args={"timeout_s": 200.0}),))

    repaired = HeuristicRepairer().repair(
        plan=plan,
        step_id="s1",
        failure={"class": "transient"},
        attempt=1,
    )

    assert repaired is not None
    assert repaired.steps[0].args["timeout_s"] >= 200.0, "修复把 200s 超时降到了 120s"


# --------------------------------------------------------------------------- #
# RVW-14 snapshot_runs 返回可变引用，不是快照
# --------------------------------------------------------------------------- #


def test_snapshot_runs_is_a_real_snapshot(harness) -> None:
    start_run(harness.writer, "r1")

    snapshot = harness.world.snapshot_runs()
    snapshot[0].status = "corrupted"

    assert harness.world.runs["r1"].status == "running", "改动快照污染了投影本体"
