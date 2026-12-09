"""JAgent v8 · 唯一写入口。

任何状态变更都必须经过这里：它做三件事——
1. 校验转移（非法转移写一条 `illegal: true` 事件后抛错，拒绝本身也是事实）；
2. 写事件（append-only）；
3. 把事件喂给内存里的 World，保证读到的永远是刚写下的东西。

run 侧的拒绝走 `run.transition_rejected`（RT-04b）：不新增“假状态”，也不复用
`step.state_changed`（那会把 step 语义塞进 run）。折叠层对未知事件是宽容的
（只记 diagnostic），所以这条事件只留痕、不改投影——详见 fold.apply_event。
"""

from __future__ import annotations

from contextlib import contextmanager
from typing import Any, Iterator, Sequence

from ..contracts import Event, EventDraft, EventType, StepStatus, payload_run_id
from .fold import World, apply_event, fold
from .statemachine import RUN_TERMINAL, IllegalTransitionError, ensure_run, ensure_step
from .store import EventStore, SeqConflictError

#: 会改变 `run.status` 的事件 → 它想让 run 去的状态（RT-04c）。
#: 这张表用于同一批内的状态推进，并识别哪些草稿是终态写入（需要账本权威判定）；
#: 终态吸收本身拒绝**任何**带终态 run_id 的事件（I1：终态不可改写，见 emit_many）。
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


class Writer:
    #: 终态写入的并发重试上限。冲突意味着账本在守卫之后变了，以账本重算即可收敛。
    _CAS_RETRIES = 3

    def __init__(self, store: EventStore, world: World, session_id: str) -> None:
        self.store = store
        self.world = world
        self.session_id = session_id

    @contextmanager
    def commit(self) -> Iterator[None]:
        """唯一写入门禁：所有读-改-写决策都在这个锁内完成。"""
        with self.store.write_lock:
            yield

    # ---------------------------------------------------------------- basics --
    def emit(
        self, type_: EventType, payload: dict[str, Any], *, run_id: str | None = None, step_id: str | None = None
    ) -> Event:
        # 终态保护统一在 emit_many 里做：拒绝时写一条 run.transition_rejected 代替原事件，
        # 所以这里拿到的是“实际写下的事实”（拒绝本身也是事实），不是被拒的草稿。
        full_payload = {**payload, "run_id": run_id} if run_id is not None else payload
        return self.emit_many([EventDraft(type_, full_payload, self.session_id, step_id)])[0]

    def emit_many(self, drafts: Sequence[EventDraft]) -> list[Event]:
        """守卫、落账本与投影应用在同一写锁内完成，封闭终态提交窗口。"""
        with self.commit():
            return self._emit_many_locked(drafts)

    def _emit_many_locked(self, drafts: Sequence[EventDraft]) -> list[Event]:
        # I1：终态是吸收态。run 一旦 completed/failed/cancelled，任何带这个 run_id
        # 的事件都拒绝——不只是会改 run.status 的 8 种 run 状态事件：`step.finished`
        # 能清空 artifact_refs / 追加 evidence_seqs，`plan.amended` 能把 passed 改回
        # pending，`artifact.written` 能往终态 run 里塞产物（BUG2-01）。
        # 投影只是缓存，不能充当准入权威（D-064）。终态写入先固定账本尾部 seq，
        # 再从账本重算 run 状态做守卫：先固定 seq 保证"读到的终态"与"要写的位置"
        # 之间没有别人插队；若仍有插队，append 的 expected_seq 检查会冲突并重试。
        draft_list = list(drafts)
        needs_authority = self._has_terminal(draft_list)
        run_scoped = any(payload_run_id(draft) is not None for draft in draft_list)
        events: list[Event] = []
        for attempt in range(self._CAS_RETRIES):
            expected_seq = self.store.max_seq() if run_scoped else None
            authoritative = self._authoritative_projection() if needs_authority or attempt else None
            accepted = self._expand_amended(self._apply_terminal_guard(drafts, projected=authoritative))
            try:
                events = self.store.append(accepted, expected_seq=expected_seq)
                break
            except SeqConflictError:
                if attempt == self._CAS_RETRIES - 1:
                    raise
        # D-045：写投影与 HTTP 线程池的读互斥；一次 emit 是一批原子投影。
        with self.world.lock:
            for event in events:
                apply_event(self.world, event)
        return events

    def _authoritative_projection(self) -> dict[str, str]:
        """从账本重算 run 状态；终态写入的准入依据，不能用旧投影猜。"""
        return {run_id: str(run.status) for run_id, run in fold(self.store.read()).runs.items()}

    @staticmethod
    def _has_terminal(drafts: list[EventDraft]) -> bool:
        return any(
            payload_run_id(draft) is not None and _RUN_STATE_TARGETS.get(draft.type) in RUN_TERMINAL for draft in drafts
        )

    def _apply_terminal_guard(
        self, drafts: Sequence[EventDraft], *, projected: dict[str, str] | None = None
    ) -> list[EventDraft]:
        """终态吸收 + 非终态合法性校验：两种拒绝都写成 `run.transition_rejected`。"""
        with self.world.lock:
            current_projection = (
                projected
                if projected is not None
                else {run_id: str(run.status) for run_id, run in self.world.runs.items()}
            )
            accepted: list[EventDraft] = []
            for draft in drafts:
                target = _RUN_STATE_TARGETS.get(draft.type)
                run_id = payload_run_id(draft)
                current = current_projection.get(run_id) if run_id is not None else None
                if draft.type is not EventType.RUN_TRANSITION_REJECTED and current is not None:
                    if current in RUN_TERMINAL:
                        # 吸收态：终态 run 上的任何事件（含无 target 的 step 级事件）都拒绝。
                        accepted.append(self._rejected_draft(draft, current, target or current, absorbing=True))
                        continue
                    if target is not None:
                        # BUG2-02：非终态的 run 状态事件同样过合法性校验——
                        # running→planning 的倒退/重复不再静默改写投影。
                        try:
                            ensure_run(current, target)
                        except IllegalTransitionError:
                            accepted.append(self._rejected_draft(draft, current, target, absorbing=False))
                            continue
                accepted.append(draft)
                if target is not None and run_id is not None:
                    current_projection[run_id] = target
            return accepted

    def _expand_amended(self, drafts: list[EventDraft]) -> list[EventDraft]:
        """PLAN_AMENDED 的失效步骤必须留下 STEP_STATE_CHANGED 审计痕迹（RVW-10）。

        写只走 Writer：状态转移在草稿展开时显式发出，fold 不再直接写 step.status。
        """

        out: list[EventDraft] = []
        for draft in drafts:
            out.append(draft)
            run_id = payload_run_id(draft)
            if draft.type is not EventType.PLAN_AMENDED or run_id is None:
                continue
            run = self.world.runs.get(run_id)
            if run is None:
                continue
            reason = str(draft.payload.get("reason") or "amended")
            allowed = {str(step.get("id")) for step in draft.payload.get("plan", {}).get("steps", [])}
            for step_id in draft.payload.get("invalidated") or ():
                if step_id not in allowed:
                    continue
                state = run.steps.get(step_id)
                if state is None:
                    continue
                if state.status == StepStatus.PASSED:
                    out.append(self._amended_state_draft(draft, step_id, "passed", "stale", reason))
                    out.append(self._amended_state_draft(draft, step_id, "stale", "pending", reason))
                elif state.status == StepStatus.FAILED:
                    out.append(self._amended_state_draft(draft, step_id, "failed", "pending", reason))
        return out

    @staticmethod
    def _amended_state_draft(source: EventDraft, step_id: str, from_: str, to: str, reason: str) -> EventDraft:
        payload: dict[str, Any] = {"step_id": step_id, "from": from_, "to": to, "reason": f"amended:{reason}"}
        run_id = payload_run_id(source)
        if run_id is not None:
            payload["run_id"] = run_id
        return EventDraft(
            EventType.STEP_STATE_CHANGED,
            payload,
            source.session_id,
            step_id,
        )

    @staticmethod
    def _rejected_draft(draft: EventDraft, current: str, to: str, *, absorbing: bool) -> EventDraft:
        """把被拒的草稿替换成一条 `run.transition_rejected`（拒绝本身也是事实）。"""
        payload: dict[str, Any] = {
            "from": current,
            "to": to,
            "reason": (f"run is already {current}" if absorbing else f"illegal run transition {current} -> {to}"),
            "illegal": True,
            # 被拒的原事件类型：拒绝事件必须能独立回答“谁想改什么”。
            "rejected_type": draft.type.value,
            # current：`to` 对非 run 状态事件没有意义，读这个字段。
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

    # ------------------------------------------------------------ transitions --
    def step_to(self, run_id: str, step_id: str, to: str, reason: str) -> Event:
        run = self.world.runs[run_id]
        current = run.steps[step_id].status if step_id in run.steps else "pending"
        try:
            ensure_step(current, to)
        except IllegalTransitionError:
            # 拒绝也要留痕，然后再抛
            self.emit(
                EventType.STEP_STATE_CHANGED,
                {"step_id": step_id, "from": current, "to": to, "reason": reason, "illegal": True},
                run_id=run_id,
                step_id=step_id,
            )
            raise
        return self.emit(
            EventType.STEP_STATE_CHANGED,
            {"step_id": step_id, "from": current, "to": to, "reason": reason},
            run_id=run_id,
            step_id=step_id,
        )

    def run_to(self, run_id: str, to: str, reason: str = "illegal_run_transition") -> None:
        run = self.world.runs[run_id]
        try:
            ensure_run(run.status, to)
        except IllegalTransitionError:
            # RT-04b：run 的拒绝也要留痕（第 2 次拒绝也要落记录，否则静默吞掉）。
            self._record_rejected_transition(run_id, run.status, to, reason, step_id=None)
            raise
        # 成功路径必须落事实：Writer 是唯一写点，只校验不改投影等于死代码（RVW-07）。
        type_, payload = self._run_state_fact(run_id, to, reason)
        self.emit(type_, payload, run_id=run_id)

    @staticmethod
    def _run_state_fact(run_id: str, to: str, reason: str) -> tuple[EventType, dict[str, Any]]:
        if to == "completed":
            return EventType.RUN_COMPLETED, {"result": {"run_id": run_id, "verdict": "completed", "summary": reason}}
        if to == "failed":
            return EventType.RUN_FAILED, {"reason": reason}
        if to == "cancelled":
            return EventType.RUN_CANCELLED, {"reason": reason}
        if to == "planning":
            return EventType.RUN_STARTED, {"run_id": run_id, "kind": "execute", "env": {}}
        if to == "waiting_human":
            return EventType.RUN_SUSPENDED, {"at_step": reason}
        return EventType.RUN_RESUMED, {"from_seq": 0}

    def _record_rejected_transition(
        self, run_id: str, from_: str, to: str, reason: str, *, step_id: str | None
    ) -> Event:
        """写一条 `run.transition_rejected`：拒绝是事实，但投影一点都不能动。"""
        return self.emit(
            EventType.RUN_TRANSITION_REJECTED,
            {"from": from_, "to": to, "reason": reason, "illegal": True},
            run_id=run_id,
            step_id=step_id,
        )

    # -------------------------------------------------------------- helpers --
    def budget(self, run_id: str, kind: str, delta: float = 1.0) -> None:
        run = self.world.runs[run_id]
        total = float(run.budget.get(kind, 0.0)) + float(delta)
        self.emit(
            EventType.BUDGET_CONSUMED,
            {"kind": kind, "delta": float(delta), "total": total},
            run_id=run_id,
        )
