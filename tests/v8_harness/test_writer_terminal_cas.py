"""I1 终态原子性：两个写者不能为同一个 run 落两条终态事实（D-064）。

现场推演：Writer A 在 `world.lock` 内看到 run 还活着，松锁后卡在
`store.append` 之前；Writer B 随后也看到旧投影，先一步把 `run.cancelled`
写进事件库。旧实现里 A 恢复后照样追加 `run.completed`，账本出现两个
互相矛盾的终态，fold 只认第一条——事件真相与投影永久分叉。

修法不在投影上再加第二个"终态意图"副本，而是复用事件库自带的
`expected_seq` 乐观并发检查：写终态时把账本当前尾部序号作为前提，
账本在事务内发现前提已变就让后到者落 `run.transition_rejected`。

本测试用可控的穿插把竞态变成确定性红/绿：第一个 append 被挡住，
等第二个写者完整落盘后才放行。
"""

from __future__ import annotations

import threading
import time
from pathlib import Path

from jagent.contracts import EventDraft, EventType, Plan, Step, payload_run_id, plan_to_dict
from jagent.harness.fold import World, fold
from jagent.harness.store import EventStore
from jagent.harness.writer import Writer


class InterleavingStore:
    """包一层真事件库，只拦截 append 的时序；其余能力原样透传。"""

    def __init__(self, real: EventStore) -> None:
        self._real = real
        self._first_entered = threading.Event()
        self._release_first = threading.Event()
        self._count = 0
        self._lock = threading.Lock()

    def __getattr__(self, name: str):
        return getattr(self._real, name)

    def append(self, drafts, expected_seq=None):
        is_terminal = any(draft.type in (EventType.RUN_COMPLETED, EventType.RUN_CANCELLED) for draft in drafts)
        index = 0
        if is_terminal:
            with self._lock:
                self._count += 1
                index = self._count
            if index == 1:
                self._first_entered.set()
                assert self._release_first.wait(5), "第一个终态 append 没有被放行"
        result = self._real.append(drafts, expected_seq=expected_seq)
        if is_terminal and index == 2:
            self._release_first.set()
        return result


def test_two_writers_can_only_commit_one_terminal_event(tmp_path: Path) -> None:
    """Given 一个活着的 run 和两个共享账本的 Writer，
    When 两者在对方 append 之前都通过终态守卫、先后尝试写终态，
    Then 账本里只有一条终态事实，另一条被改写成 run.transition_rejected，
    且从账本重放的投影与写者看到的状态一致。"""

    real = EventStore(tmp_path / "events.db")
    other = EventStore(tmp_path / "events.db")
    store = InterleavingStore(real)
    world = World()
    writer_a = Writer(store, world, "s_a")
    writer_b = Writer(other, world, "s_b")
    run_id = "run_race"

    writer_a.emit(
        EventType.RUN_STARTED,
        {"run_id": run_id, "kind": "execute", "env": {"git_commit": "t", "config_hash": "t"}},
        run_id=run_id,
    )
    plan = Plan(steps=(Step(id="s1", tool="probe", verify=None),))
    writer_a.emit(
        EventType.PLAN_FROZEN,
        {"plan": plan_to_dict(plan), "plan_hash": plan.hash(), "version": 1},
        run_id=run_id,
    )

    errors: list[BaseException] = []

    def finish() -> None:
        try:
            writer_a.emit(
                EventType.RUN_COMPLETED,
                {"result": {"run_id": run_id, "verdict": "completed", "summary": "done"}},
                run_id=run_id,
            )
        except BaseException as exc:  # noqa: BLE001 - 线程异常带回主线程断言
            errors.append(exc)

    def cancel() -> None:
        try:
            writer_b.emit(EventType.RUN_CANCELLED, {"reason": "race"}, run_id=run_id)
        except BaseException as exc:  # noqa: BLE001 - 线程异常带回主线程断言
            errors.append(exc)

    finisher = threading.Thread(target=finish)
    finisher.start()
    assert store._first_entered.wait(5), "第一个写者没有进入 append"
    canceller = threading.Thread(target=cancel)
    canceller.start()
    canceller.join(timeout=5)
    store._release_first.set()
    finisher.join(timeout=5)

    assert not canceller.is_alive() and not finisher.is_alive(), "写线程没有在限定时间结束"
    assert not errors, f"写线程抛错：{errors!r}"

    events = real.read()
    terminals = [event for event in events if event.type in (EventType.RUN_COMPLETED, EventType.RUN_CANCELLED)]
    assert len(terminals) == 1, f"账本里出现了 {len(terminals)} 条终态事实：{[e.type.value for e in terminals]}"

    rejected = [event for event in events if event.type is EventType.RUN_TRANSITION_REJECTED]
    assert len(rejected) == 1, f"应该有且只有一条拒绝记录，实际 {len(rejected)} 条"
    assert rejected[0].payload["rejected_type"] in ("run.completed", "run.cancelled")

    replayed = fold(events)
    assert replayed.runs[run_id].status == terminals[0].type.removeprefix("run.")
    assert world.runs[run_id].status == replayed.runs[run_id].status

    other.close()
    real.close()


class BenignConflictStore:
    """在终态 append 之前插入一笔无关事件，制造"账本变了但 run 还活着"。"""

    def __init__(self, real: EventStore, inject) -> None:
        self._real = real
        self._inject = inject
        self._injected = False

    def __getattr__(self, name: str):
        return getattr(self._real, name)

    def append(self, drafts, expected_seq=None):
        if not self._injected and any(
            draft.type in (EventType.RUN_COMPLETED, EventType.RUN_CANCELLED) for draft in drafts
        ):
            self._injected = True
            self._inject()
        return self._real.append(drafts, expected_seq=expected_seq)


def test_terminal_write_retries_when_only_an_unrelated_event_raced(tmp_path: Path) -> None:
    """Given 一个活着的 run，When 另一个写者在终态 append 前只写了无关事件，
    Then 终态写入重试后照常成功，不会被误判成"别人已经结束"的拒绝记录。"""

    real = EventStore(tmp_path / "events.db")
    world = World()
    writer_a = Writer(real, world, "s_a")
    run_id = "run_benign"

    writer_a.emit(
        EventType.RUN_STARTED,
        {"run_id": run_id, "kind": "execute", "env": {"git_commit": "t", "config_hash": "t"}},
        run_id=run_id,
    )
    plan = Plan(steps=(Step(id="s1", tool="probe", verify=None),))
    writer_a.emit(
        EventType.PLAN_FROZEN,
        {"plan": plan_to_dict(plan), "plan_hash": plan.hash(), "version": 1},
        run_id=run_id,
    )

    def unrelated() -> None:
        real.append([EventDraft(EventType.TURN_ENDED, {"outcome": "answered"}, "s_c")])

    writer_a.store = BenignConflictStore(real, unrelated)
    writer_a.emit(
        EventType.RUN_COMPLETED,
        {"result": {"run_id": run_id, "verdict": "completed", "summary": "done"}},
        run_id=run_id,
    )

    events = real.read()
    terminals = [event for event in events if event.type is EventType.RUN_COMPLETED]
    assert len(terminals) == 1
    assert [event for event in events if event.type is EventType.RUN_TRANSITION_REJECTED] == []
    assert len([event for event in events if event.type is EventType.TURN_ENDED]) == 1
    assert world.runs[run_id].status == "completed"

    real.close()


class TerminalCommitGapStore:
    """把终态 append 的提交与投影应用之间撕开一条确定性窗口。"""

    def __init__(self, real: EventStore) -> None:
        self._real = real
        self._committed = threading.Event()
        self._release = threading.Event()

    def __getattr__(self, name: str):
        return getattr(self._real, name)

    def append(self, drafts, expected_seq=None):
        result = self._real.append(drafts, expected_seq=expected_seq)
        if any(draft.type is EventType.RUN_CANCELLED for draft in drafts):
            self._committed.set()
            assert self._release.wait(5), "终态 append 没有被放行"
        return result


def test_non_terminal_event_cannot_slip_into_terminal_commit_gap(tmp_path: Path) -> None:
    """终态已落账本但投影未更新时，普通步骤事件也必须被守卫改写成拒绝记录。"""
    real = EventStore(tmp_path / "events.db")
    world = World()
    writer_a = Writer(real, world, "s_a")
    writer_b = Writer(real, world, "s_b")
    run_id = "run_gap"

    writer_a.emit(
        EventType.RUN_STARTED,
        {"run_id": run_id, "kind": "execute", "env": {"git_commit": "t", "config_hash": "t"}},
        run_id=run_id,
    )
    plan = Plan(steps=(Step(id="s1", tool="probe", verify=None),))
    writer_a.emit(
        EventType.PLAN_FROZEN,
        {"plan": plan_to_dict(plan), "plan_hash": "frozen", "version": 1},
        run_id=run_id,
    )

    gap = TerminalCommitGapStore(real)
    writer_a.store = gap
    errors: list[BaseException] = []

    def cancel() -> None:
        try:
            writer_a.emit(EventType.RUN_CANCELLED, {"reason": "late"}, run_id=run_id)
        except BaseException as exc:  # noqa: BLE001 - 线程异常带回主线程断言
            errors.append(exc)

    def late_step() -> None:
        try:
            writer_b.emit(
                EventType.STEP_FINISHED,
                {"step_id": "s1", "status": "passed", "artifact_refs": [], "observations": {}},
                run_id=run_id,
                step_id="s1",
            )
        except BaseException as exc:  # noqa: BLE001
            errors.append(exc)

    canceller = threading.Thread(target=cancel)
    canceller.start()
    assert gap._committed.wait(5), "终态 append 没有提交"
    intruder = threading.Thread(target=late_step)
    intruder.start()
    time.sleep(0.1)
    gap._release.set()
    canceller.join(timeout=5)
    intruder.join(timeout=5)

    assert not canceller.is_alive() and not intruder.is_alive(), "写线程没有在限定时间结束"
    assert not errors, f"写线程抛错：{errors!r}"

    events = real.read()
    assert [event for event in events if event.type is EventType.STEP_FINISHED] == [], "终态提交后不得再落原始步骤事件"
    rejected = [event for event in events if event.type is EventType.RUN_TRANSITION_REJECTED]
    assert len(rejected) == 1, f"应有一条拒绝记录，实际 {len(rejected)} 条"
    assert rejected[0].payload["rejected_type"] == "step.finished"
    real.close()


class ExternalTerminalStore:
    """在普通 run 事件落账本前，模拟另一个进程先写入终态。"""

    def __init__(self, real: EventStore, other: EventStore) -> None:
        self._real = real
        self._other = other
        self._injected = False

    def __getattr__(self, name: str):
        return getattr(self._real, name)

    def append(self, drafts, expected_seq=None):
        if not self._injected and any(draft.type is EventType.STEP_FINISHED for draft in drafts):
            self._injected = True
            run_id = payload_run_id(drafts[0])
            self._other.append([EventDraft(EventType.RUN_CANCELLED, {"reason": "external", "run_id": run_id}, "s_ext")])
        return self._real.append(drafts, expected_seq=expected_seq)


def test_non_terminal_emit_retries_when_another_process_ends_the_run(tmp_path: Path) -> None:
    """跨进程先写终态时，普通步骤事件必须 CAS 冲突后重算守卫，而不是直接落账。"""
    real = EventStore(tmp_path / "events.db")
    other = EventStore(tmp_path / "events.db")
    world = World()
    writer = Writer(real, world, "s_a")
    run_id = "run_cross_process"

    writer.emit(
        EventType.RUN_STARTED,
        {"run_id": run_id, "kind": "execute", "env": {"git_commit": "t", "config_hash": "t"}},
        run_id=run_id,
    )
    plan = Plan(steps=(Step(id="s1", tool="probe", verify=None),))
    writer.emit(
        EventType.PLAN_FROZEN,
        {"plan": plan_to_dict(plan), "plan_hash": "frozen", "version": 1},
        run_id=run_id,
    )

    writer.store = ExternalTerminalStore(real, other)
    emitted = writer.emit(
        EventType.STEP_FINISHED,
        {"step_id": "s1", "status": "passed", "artifact_refs": [], "observations": {}},
        run_id=run_id,
        step_id="s1",
    )

    assert emitted.type is EventType.RUN_TRANSITION_REJECTED
    assert emitted.payload["rejected_type"] == "step.finished"
    events = real.read()
    assert [e for e in events if e.type is EventType.STEP_FINISHED] == []
    assert len([e for e in events if e.type is EventType.RUN_CANCELLED]) == 1
    other.close()
    real.close()
