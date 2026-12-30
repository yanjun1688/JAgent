"""请求视图：从事件流重建一次 PES 请求的完整状态（零模型调用）。

同一份事件流上的唯一只读投影。
回放保真（I8）靠这份视图比对。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from .contracts import (
    Event,
    EventType,
    Step,
    plan_from_dict,
)
from .types import Capability, FrozenPlan, PlanDraft, TaskDraft, plan_digest

STAGES = ("planning", "executing", "summarizing")


@dataclass
class StepView:
    step_id: str
    tool: str = ""
    status: str = "pending"
    verification: str = ""
    error_code: str | None = None
    observations: dict[str, Any] = field(default_factory=dict)
    artifacts: tuple[str, ...] = ()
    attempts: int = 0
    decision: str | None = None
    #: 单次执行耗时（毫秒），来自 step.finished；用于定位慢步。
    duration_ms: int | None = None


@dataclass
class RequestView:
    request_id: str = ""
    session_id: str = ""
    status: str = "unknown"
    stages: dict[str, dict[str, Any]] = field(default_factory=dict)
    plan_version: int = 0
    plan_digest: str = ""
    steps: dict[str, StepView] = field(default_factory=dict)
    step_order: list[str] = field(default_factory=list)
    approvals: list[dict[str, Any]] = field(default_factory=list)
    decisions: list[dict[str, Any]] = field(default_factory=list)
    failures: list[dict[str, Any]] = field(default_factory=list)
    model_calls: list[dict[str, Any]] = field(default_factory=list)
    summary: dict[str, Any] | None = None
    writebacks: list[dict[str, Any]] = field(default_factory=list)
    degraded: bool = False
    revised: list[dict[str, Any]] = field(default_factory=list)
    clarify: dict[str, Any] | None = None
    terminal: bool = False
    #: 已收到取消请求（非终态）；执行体收口后 status 才变 cancelled。
    cancel_requested: bool = False
    failure_reason: str = ""
    events: int = 0
    #: Planning 的每一次尝试与拒绝（模型起草了几次、被拒几次、为什么）。
    plan_attempts: list[dict[str, Any]] = field(default_factory=list)
    plan_rejections: list[dict[str, Any]] = field(default_factory=list)
    #: 全部产物（含挂起前后），step 级另在 StepView.artifacts 里留一份。
    artifacts: list[dict[str, Any]] = field(default_factory=list)
    #: 预算消耗累计（kind → total）。
    budget: dict[str, float] = field(default_factory=dict)
    #: 被 Writer 拒绝的非法状态转移（正常应为空）。
    illegal: list[dict[str, Any]] = field(default_factory=list)

    # ------------------------------------------------------------------ views --
    def models_by_stage(self) -> dict[str, int]:
        out: dict[str, int] = {}
        for call in self.model_calls:
            stage = str(call.get("stage") or "")
            out[stage] = out.get(stage, 0) + 1
        return out

    def plan_events(self) -> int:
        return (1 if self.plan_version else 0) + len(self.revised)

    def passed_steps(self) -> tuple[str, ...]:
        return tuple(s for s, v in self.steps.items() if v.status == "passed")


# --------------------------------------------------------------------------- #
# 投影
# --------------------------------------------------------------------------- #
def project(events: list[Event]) -> RequestView:  # noqa: C901 - 事件投影就是一张大分派表，按事件类型逐条读最清楚
    view = RequestView()
    view.events = len(events)

    for event in events:
        kind = event.type
        payload = event.payload

        # 终态粘滞：run.completed/failed/cancelled 之后到达的事件不改变视图。
        # 取消与执行并发时写入方还会补写 plan/stage 事件（见 docs/jagent-bugs.md B2），
        # 这些事件不该把「已取消」翻回「运行中」。
        if view.terminal:
            continue

        if kind is EventType.RUN_STARTED:
            view.request_id = str(payload.get("run_id") or event.step_id or view.request_id)
            view.session_id = event.session_id
            view.status = "planning"
        elif kind is EventType.CONTEXT_CREATED:
            view.request_id = str(payload.get("request_id") or view.request_id)
            view.session_id = event.session_id
        elif kind is EventType.CLARIFY_ASKED:
            view.clarify = {
                "round": payload.get("round"),
                "question": (payload.get("questions") or [{}])[0].get("text", ""),
                "options": (payload.get("questions") or [{}])[0].get("options", []),
            }
            view.status = "needs_input"
        elif kind is EventType.PLAN_DEGRADED:
            view.degraded = True
        elif kind is EventType.PLAN_PROPOSED:
            plan = payload.get("plan") or {}
            tasks = plan.get("tasks") or plan.get("steps") or ()
            view.plan_attempts.append(
                {
                    "attempt": payload.get("attempt"),
                    "plan_hash": str(payload.get("plan_hash") or ""),
                    "tasks": len(tasks),
                }
            )
        elif kind is EventType.PLAN_REJECTED:
            view.plan_rejections.append(
                {
                    # 首次规划的草案用 attempt；replan 被拒用 plan_version（语义不同）。
                    "attempt": payload.get("attempt"),
                    "plan_version": payload.get("plan_version"),
                    "plan_hash": str(payload.get("plan_hash") or ""),
                    "issues": list(payload.get("issues") or ()),
                }
            )
        elif kind is EventType.ARTIFACT_WRITTEN:
            record = {
                "artifact_id": payload.get("artifact_id"),
                "sha256": payload.get("sha256"),
                "bytes": payload.get("bytes"),
                "mime": payload.get("mime"),
            }
            view.artifacts.append(record)
            if event.step_id:
                step = _step(view, event.step_id)
                aid = str(payload.get("artifact_id") or "")
                if aid and aid not in step.artifacts:
                    step.artifacts = (*step.artifacts, aid)
        elif kind is EventType.BUDGET_CONSUMED:
            key = str(payload.get("kind") or "")
            view.budget[key] = float(payload.get("total") or 0.0)
        elif kind is EventType.RUN_TRANSITION_REJECTED:
            view.illegal.append(dict(payload))
        elif kind is EventType.PLAN_FROZEN:
            frozen = frozen_from_payload(payload)
            view.plan_version = int(payload.get("version") or 1)
            view.plan_digest = str(payload.get("plan_hash") or "")
            view.status = "running"
            _index_steps(view, frozen)
        elif kind is EventType.PLAN_REVISED:
            frozen = frozen_from_payload(payload)
            invalidated = {str(s) for s in (payload.get("invalidated") or ()) if s}
            view.revised.append(
                {
                    "kind": payload.get("kind"),
                    "version": payload.get("version"),
                    "invalidated": payload.get("invalidated") or [],
                    "damage": payload.get("damage"),
                }
            )
            view.plan_version = int(payload.get("version") or view.plan_version)
            view.plan_digest = str(payload.get("plan_hash") or view.plan_digest)
            _index_steps(view, frozen, invalidated=invalidated)
        elif kind is EventType.STAGE_STARTED:
            view.stages.setdefault(str(payload.get("stage")), {})["started_at"] = event.at
            view.stages[str(payload.get("stage"))]["version"] = payload.get("stage_version")
        elif kind is EventType.STAGE_FINISHED:
            stage = view.stages.setdefault(str(payload.get("stage")), {})
            stage["duration_ms"] = payload.get("duration_ms")
            stage["ok"] = payload.get("ok")
        elif kind is EventType.STEP_STARTED:
            step = _step(view, payload.get("step_id"))
            step.status = "running"
            step.attempts = int(payload.get("attempt") or step.attempts)
        elif kind is EventType.STEP_FINISHED:
            step = _step(view, payload.get("step_id"))
            step.status = "ok" if payload.get("status") == "ok" else "failed"
            step.duration_ms = payload.get("duration_ms")
            step.error_code = payload.get("error_code")
            step.observations = dict(payload.get("observations") or {})
            step.artifacts = tuple(payload.get("artifact_refs") or ())
        elif kind is EventType.STEP_VERIFIED:
            step = _step(view, payload.get("step_id"))
            step.verification = str(payload.get("verification") or "")
            if payload.get("result") == "passed":
                step.status = "passed"
            elif payload.get("result") == "failed":
                step.status = "failed"
                step.error_code = step.error_code or str(payload.get("reason") or "")[:120]
        elif kind is EventType.FAILURE_CLASSIFIED:
            view.failures.append(dict(payload))
        elif kind is EventType.COMMITMENT_DECIDED:
            view.decisions.append(dict(payload))
            step = _step(view, payload.get("step_id"))
            step.decision = str(payload.get("decision") or "")
        elif kind is EventType.MODEL_CALLED:
            record = dict(payload)
            record["stage"] = _stage_at(view)
            view.model_calls.append(record)
        elif kind is EventType.APPROVAL_REQUESTED:
            view.approvals.append(dict(payload))
            view.status = "waiting_human"
        elif kind is EventType.APPROVAL_RECEIVED:
            for approval in view.approvals:
                if approval.get("token") == payload.get("token"):
                    approval["decision"] = payload.get("decision")
            view.status = "running"
        elif kind is EventType.APPROVAL_RESOLVED:
            view.status = "running"
        elif kind is EventType.RUN_SUSPENDED:
            view.status = "waiting_human"
        elif kind is EventType.RUN_RESUMED:
            view.status = "running"
        elif kind is EventType.SUMMARY_RENDERED:
            view.summary = dict(payload)
        elif kind is EventType.WRITEBACK_COMMITTED:
            view.writebacks.append(dict(payload))
        elif kind is EventType.RUN_COMPLETED:
            view.status = "completed"
            view.terminal = True
        elif kind is EventType.RUN_FAILED:
            view.status = "failed"
            view.terminal = True
            view.failure_reason = str(payload.get("reason") or "")
        elif kind is EventType.CANCEL_REQUESTED:
            view.cancel_requested = True
        elif kind is EventType.RUN_CANCELLED:
            view.status = "cancelled"
            view.terminal = True
            view.failure_reason = str(payload.get("reason") or "")

    if view.status == "running" and not view.terminal and view.plan_version == 0:
        view.status = "planning"
    return view


def _stage_at(view: RequestView) -> str:
    order = [s for s in STAGES if s in view.stages]
    for stage in reversed(order):
        if "duration_ms" not in view.stages.get(stage, {}):
            return stage
    return order[-1] if order else ""


def _step(view: RequestView, step_id: Any) -> StepView:
    key = str(step_id or "")
    if key not in view.steps:
        view.steps[key] = StepView(step_id=key)
        view.step_order.append(key)
    return view.steps[key]


def _index_steps(view: RequestView, frozen: FrozenPlan, *, invalidated: set[str] | None = None) -> None:
    inv = invalidated or set()
    for step_id in inv:
        dropped = view.steps.get(step_id)
        if dropped is not None:
            dropped.status = "pending"
            dropped.observations = {}
            dropped.error_code = None
    for step in frozen.steps:
        existing = view.steps.get(step.id)
        if existing is None:
            view.steps[step.id] = StepView(step_id=step.id, tool=step.tool)
            view.step_order.append(step.id)
        else:
            if step.id in inv or existing.tool != step.tool:
                existing.status = "pending"
                existing.observations = {}
                existing.error_code = None
            existing.tool = step.tool


# --------------------------------------------------------------------------- #
# 计划重建（恢复用：不调模型）
# --------------------------------------------------------------------------- #
def frozen_from_payload(payload: dict[str, Any]) -> FrozenPlan:
    plan = plan_from_dict(dict(payload.get("plan") or {}))
    caps_raw = payload.get("capability_snapshot") or {}
    caps = {name: Capability.from_dict(data) for name, data in caps_raw.items() if isinstance(data, dict)}
    draft = PlanDraft(
        tasks=tuple(
            TaskDraft(
                key=step.id,
                capability=_capability_for(caps, step),
                args=dict(step.args),
                depends_on=tuple(step.depends_on),
            )
            for step in plan.steps
        ),
        rationale=str(payload.get("rationale") or ""),
        degraded=bool(payload.get("degraded")),
    )
    return FrozenPlan(
        draft=draft,
        steps=tuple(plan.steps),
        capability_snapshot=caps,
        tool_snapshot=(),
        tool_snapshot_hash=str(payload.get("tool_snapshot") or ""),
        version=int(payload.get("version") or 1),
        digest=str(payload.get("plan_hash") or plan_digest(draft)),
        frozen_at=0.0,
    )


def _capability_for(caps: dict[str, Capability], step: Step) -> str:
    for cap in caps.values():
        if step.tool in cap.tools:
            return cap.name
    return step.tool
