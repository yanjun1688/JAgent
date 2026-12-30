"""事件账本唯一写入口。

职责：
1. 校验 run 状态转移（终态吸收与非法转移都写成 `run.transition_rejected` 留痕）；
2. 写入事件（append-only，带 `expected_seq` 乐观并发重试）；
3. 维护内存中的 `run_id -> status` 守卫状态，避免每次非终态写入重读全库。
"""

from __future__ import annotations

import threading
from collections.abc import Iterable, Sequence
from contextlib import contextmanager
from typing import Any, Iterator

from ..contracts import Event, EventDraft, EventType, payload_run_id
from .statemachine import RUN_TERMINAL, IllegalTransitionError, ensure_run
from .store import EventStore, SeqConflictError

#: 会改变 `run.status` 的事件 → 目标状态。
_RUN_STATE_TARGETS: dict[EventType, str] = {
    EventType.RUN_STARTED: "planning",
    EventType.PLAN_FROZEN: "running",
    EventType.APPROVAL_REQUESTED: "waiting_human",
    EventType.APPROVAL_RECEIVED: "running",
    EventType.RUN_SUSPENDED: "waiting_human",
    EventType.RUN_RESUMED: "running",
    EventType.RUN_COMPLETED: "completed",
    EventType.RUN_FAILED: "failed",
    EventType.RUN_CANCELLED: "cancelled",
}


def _project_run_state(events: Iterable[Event]) -> tuple[dict[str, str], dict[str, str]]:
    """从事件流折叠每个 run 的权威状态与工具契约快照（终态不可被后续事件覆盖）。"""
    statuses: dict[str, str] = {}
    snapshots: dict[str, str] = {}
    for event in events:
        if event.type is EventType.RUN_TRANSITION_REJECTED:
            continue
        run_id = payload_run_id(event)
        if run_id is None:
            continue
        current = statuses.get(run_id)
        if current in RUN_TERMINAL:
            continue
        if event.type in (EventType.PLAN_FROZEN, EventType.PLAN_REVISED):
            snapshots[run_id] = str(event.payload.get("tool_snapshot") or "")
        target = _RUN_STATE_TARGETS.get(event.type)
        if target is not None:
            statuses[run_id] = target
    return statuses, snapshots


class Writer:
    """带终态保护与状态机守卫的事件写入器。"""

    _CAS_RETRIES = 3

    def __init__(
        self,
        store: EventStore,
        session_id: str,
        *,
        run_statuses: dict[str, str] | None = None,
        tool_snapshots: dict[str, str] | None = None,
    ) -> None:
        self.store = store
        self.session_id = session_id
        self._run_statuses: dict[str, str] = dict(run_statuses or {})
        self._tool_snapshots: dict[str, str] = dict(tool_snapshots or {})
        self._synced_seq: int = -1
        self._lock = threading.RLock()

    @classmethod
    def from_events(cls, store: EventStore, events: Sequence[Event]) -> Writer:
        """从已有请求事件流恢复 Writer，供 decide / answer / cancel 使用。"""
        statuses, snapshots = _project_run_state(events)
        writer = cls(store, events[0].session_id, run_statuses=statuses, tool_snapshots=snapshots)
        writer._synced_seq = max((ev.seq for ev in events), default=-1)
        return writer

    def tool_snapshot(self, run_id: str) -> str:
        """当前计划冻结时的工具契约快照摘要（供 Executor 派发前复核）。"""
        with self._lock:
            return self._tool_snapshots.get(run_id, "")

    @contextmanager
    def commit(self) -> Iterator[None]:
        """唯一写入门禁：所有读-改-写决策都在这个锁内完成。"""
        with self.store.write_lock:
            yield

    # ---------------------------------------------------------------- basics --
    def emit(
        self, type_: EventType, payload: dict[str, Any], *, run_id: str | None = None, step_id: str | None = None
    ) -> Event:
        full_payload = {**payload, "run_id": run_id} if run_id is not None else payload
        return self.emit_many([EventDraft(type_, full_payload, self.session_id, step_id)])[0]

    def emit_many(self, drafts: Sequence[EventDraft]) -> list[Event]:
        """守卫与落账本在同一写锁内完成，封闭终态提交窗口。"""
        with self.commit():
            return self._emit_many_locked(drafts)

    def _emit_many_locked(self, drafts: Sequence[EventDraft]) -> list[Event]:
        draft_list = list(drafts)
        needs_authority = self._has_terminal(draft_list)
        run_scoped = any(payload_run_id(draft) is not None for draft in draft_list)
        target_runs = {rid for d in draft_list if (rid := payload_run_id(d)) is not None}
        events: list[Event] = []
        authoritative: dict[str, str] | None = None
        for attempt in range(self._CAS_RETRIES):
            expected_seq = self.store.max_seq() if run_scoped else None
            stale_cache = run_scoped and (
                expected_seq != self._synced_seq or any(rid not in self._run_statuses for rid in target_runs)
            )
            authoritative = self._authoritative_projection() if needs_authority or attempt or stale_cache else None
            accepted = self._apply_terminal_guard(draft_list, projected=authoritative)
            try:
                events = self.store.append(accepted, expected_seq=expected_seq)
                if run_scoped and events:
                    self._synced_seq = max(self._synced_seq, events[-1].seq)
                elif run_scoped and expected_seq is not None:
                    self._synced_seq = max(self._synced_seq, expected_seq)
                break
            except SeqConflictError:
                if attempt == self._CAS_RETRIES - 1:
                    raise
        with self._lock:
            if authoritative is not None:
                self._run_statuses.update(authoritative)
            for event in events:
                if event.type is EventType.RUN_TRANSITION_REJECTED:
                    continue
                run_id = payload_run_id(event)
                if run_id is None or self._run_statuses.get(run_id) in RUN_TERMINAL:
                    continue
                if event.type in (EventType.PLAN_FROZEN, EventType.PLAN_REVISED):
                    self._tool_snapshots[run_id] = str(event.payload.get("tool_snapshot") or "")
                target = _RUN_STATE_TARGETS.get(event.type)
                if target is not None:
                    self._run_statuses[run_id] = target
        return events

    def _authoritative_projection(self) -> dict[str, str]:
        """终态写入前从账本重算 run 状态，避免受过时内存态影响。"""
        statuses, _ = _project_run_state(self.store.read())
        return statuses

    @staticmethod
    def _has_terminal(drafts: list[EventDraft]) -> bool:
        return any(
            payload_run_id(draft) is not None and _RUN_STATE_TARGETS.get(draft.type) in RUN_TERMINAL for draft in drafts
        )

    def _apply_terminal_guard(
        self, drafts: Sequence[EventDraft], *, projected: dict[str, str] | None = None
    ) -> list[EventDraft]:
        """终态吸收 + 非终态合法性校验：两种拒绝都写成 `run.transition_rejected`。"""
        with self._lock:
            current_projection = dict(projected) if projected is not None else dict(self._run_statuses)
            accepted: list[EventDraft] = []
            for draft in drafts:
                target = _RUN_STATE_TARGETS.get(draft.type)
                run_id = payload_run_id(draft)
                current = current_projection.get(run_id) if run_id is not None else None
                if draft.type is not EventType.RUN_TRANSITION_REJECTED and current is not None:
                    if current in RUN_TERMINAL:
                        accepted.append(self._rejected_draft(draft, current, target or current, absorbing=True))
                        continue
                    if target is not None:
                        try:
                            ensure_run(current, target)
                        except IllegalTransitionError:
                            accepted.append(self._rejected_draft(draft, current, target, absorbing=False))
                            continue
                accepted.append(draft)
                if target is not None and run_id is not None:
                    current_projection[run_id] = target
            return accepted

    @staticmethod
    def _rejected_draft(draft: EventDraft, current: str, to: str, *, absorbing: bool) -> EventDraft:
        """把被拒的草稿替换成一条 `run.transition_rejected`（拒绝本身也是事实）。"""
        payload: dict[str, Any] = {
            "from": current,
            "to": to,
            "reason": (f"run is already {current}" if absorbing else f"illegal run transition {current} -> {to}"),
            "illegal": True,
            "rejected_type": draft.type.value,
            "target_status": current,
        }
        run_id = payload_run_id(draft)
        if run_id is not None:
            payload["run_id"] = run_id
        return EventDraft(
            EventType.RUN_TRANSITION_REJECTED,
            payload,
            draft.session_id,
            draft.step_id,
        )
