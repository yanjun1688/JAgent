"""PesPipeline：三段式编排。**唯一冻结/修订计划的地方。**

    POST /requests
      ├─ Stage 1 Planning   规则快路径 → LLM → 校验 → 冻结
      ├─ Stage 2 Execute    拓扑执行 · 审批挂起 · 阈值承诺
      └─ Stage 3 Summarize  结论 + 理由 + 条件写回

一次请求一次三段式；澄清是"补输入"不是"改计划"，所以它留在 planning 里等。
"""

from __future__ import annotations

import threading
import time
import uuid
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .capability import CapabilityCatalog
from .contracts import (
    EventType,
    StepOutcome,
    digest_of,
)
from .execute import Execution, ExecutionOutcome
from .harness.artifacts import ArtifactStore
from .harness.contract_snapshot import snapshot as snapshot_tools
from .harness.executor import Executor
from .harness.fold import World, fold
from .harness.registry import ToolRegistry
from .harness.store import EventStore
from .harness.verify import Verifier
from .harness.writer import Writer
from .planning import check_draft, freeze, llm_plan, rule_plan
from .ports import ModelPort
from .projection import RequestView, frozen_from_payload, project
from .state import PesState
from .summarize import llm_summary, template_summary
from .types import CommitmentPolicy, FrozenPlan, PlanDraft, PlanningResult, Summary


@dataclass(frozen=True)
class RequestSpec:
    text: str
    session_id: str
    pipeline: str = "system"
    tenant_id: str = "default"


@dataclass
class PesOutcome:
    request_id: str
    status: str  # completed | failed | waiting_human | needs_input | cancelled
    view: RequestView
    approval_id: str = ""
    question: str = ""
    reasons: tuple[str, ...] = ()


@dataclass
class PipelineDeps:
    config: Any
    store: EventStore
    state: PesState
    registry: ToolRegistry
    catalog: CapabilityCatalog
    model: ModelPort
    artifacts: ArtifactStore
    root: Path
    policy: CommitmentPolicy = field(default_factory=CommitmentPolicy)
    stage_versions: dict[str, str] = field(default_factory=lambda: {"planning": "llm", "summarizing": "llm"})
    rules: tuple[dict[str, Any], ...] = ()
    cancel_events: dict[str, threading.Event] = field(default_factory=dict)


class PesPipeline:
    """三段式编排器。除 `cancel_events`（进程级句柄表）外不持请求状态。"""

    def __init__(self, *, deps: PipelineDeps) -> None:
        self.deps = deps

    # ================================================================ handle ==
    def handle(self, spec: RequestSpec) -> PesOutcome:
        request_id = "req_" + uuid.uuid4().hex[:12]
        world = World()
        writer = Writer(self.deps.store, world, spec.session_id)
        workspace = self.deps.root / "ws" / request_id
        workspace.mkdir(parents=True, exist_ok=True)
        cancel = threading.Event()
        self.deps.cancel_events[request_id] = cancel

        self._emit(
            writer,
            EventType.RUN_STARTED,
            {"run_id": request_id, "kind": "pes", "env": self._env()},
            request_id,
        )
        self._emit(
            writer,
            EventType.CONTEXT_CREATED,
            {
                "request_id": request_id,
                "session_id": spec.session_id,
                "pipeline": spec.pipeline,
                "tenant_id": spec.tenant_id,
                "stage_versions": dict(self.deps.stage_versions),
                "ab_bucket": _bucket(request_id),
                "text_hash": digest_of({"text": spec.text})[:16],
                # 会话/消息投影需要原文；本地单用户，按需读，不进日志。
                "text": spec.text,
            },
            request_id,
        )

        plan = self._planning_phase(request_id, writer, spec.text)
        if plan is None:
            view = self._view(request_id)
            if view.status == "needs_input":
                return PesOutcome(
                    request_id=request_id,
                    status="needs_input",
                    view=view,
                    question=str((view.clarify or {}).get("question") or ""),
                )
            return self._fail(request_id, writer, "plan_unavailable")

        return self._run_plan(request_id, writer, plan, text=spec.text, approved=frozenset(), revisions=0)

    # ================================================================ decide ==
    def decide(self, request_id: str, *, approval_id: str, decision: str, delta: str = "") -> PesOutcome:
        """人工决定 → 恢复续跑（计划已在事件里，不重算）。"""
        events = self.deps.store.read(run_id=request_id)
        if not events:
            raise KeyError(request_id)
        # 恢复：先把既有事件折叠成 World，Writer 才知道这个 run 现在是什么状态
        # （终态吸收与转移合法性都读它）。零模型调用。
        world = fold(events)
        writer = Writer(self.deps.store, world, events[0].session_id)

        approval = _pending_approval(events, approval_id)
        if approval is None:
            raise KeyError(f"approval {approval_id}")

        approved_ok = decision in ("approve", "approved", "yes")
        self._emit(
            writer,
            EventType.APPROVAL_RECEIVED,
            {"token": approval_id, "decision": "approved" if approved_ok else "rejected", "delta": delta},
            request_id,
        )
        self._emit(
            writer,
            EventType.APPROVAL_RESOLVED,
            {"token": approval_id, "applied": approved_ok},
            request_id,
        )
        if not approved_ok:
            return self._fail(request_id, writer, "approval_rejected", step_id=str(approval.get("step_id") or ""))

        self._emit(writer, EventType.RUN_RESUMED, {"from_seq": events[-1].seq}, request_id)

        plan = _current_plan(events)
        if plan is None:
            return self._fail(request_id, writer, "plan_missing")
        step_id = str(approval.get("step_id") or "")
        return self._run_plan(
            request_id,
            writer,
            plan,
            text="",
            approved=frozenset({step_id}),
            revisions=len(_revisions(events)),
        )

    # ================================================================ answer ==
    def answer(self, request_id: str, *, text: str) -> PesOutcome:
        """回答澄清：把补充后的任务描述重新交给 Planning，仍在同一个请求里。"""
        events = self.deps.store.read(run_id=request_id)
        if not events:
            raise KeyError(request_id)
        world = fold(events)
        writer = Writer(self.deps.store, world, events[0].session_id)
        plan = self._planning_phase(request_id, writer, text)
        if plan is None:
            view = self._view(request_id)
            if view.status == "needs_input":
                return PesOutcome(
                    request_id=request_id,
                    status="needs_input",
                    view=view,
                    question=str((view.clarify or {}).get("question") or ""),
                )
            return self._fail(request_id, writer, "plan_unavailable")
        return self._run_plan(request_id, writer, plan, text=text, approved=frozenset(), revisions=0)

    # ================================================================ cancel ==
    def cancel(self, request_id: str, reason: str = "user cancelled") -> None:
        event = self.deps.cancel_events.get(request_id)
        if event is not None:
            event.set()
        events = self.deps.store.read(run_id=request_id)
        if not events:
            return
        world = fold(events)
        writer = Writer(self.deps.store, world, events[0].session_id)
        if any(e.type is EventType.RUN_COMPLETED for e in events):
            return
        try:
            self._emit(writer, EventType.RUN_CANCELLED, {"reason": reason}, request_id)
        except Exception:  # 终态吸收：已经终态就什么都不用做
            return

    # ========================================================== stage 1 plan ==
    def _planning_phase(self, request_id: str, writer: Writer, text: str) -> FrozenPlan | None:  # noqa: C901 - 三段式的第一段：快路径/模型/重拒/降级都在这里，线性可读
        self._open_stage(writer, request_id, "planning")
        catalog = self.deps.catalog
        budget = self.deps.config.budget
        max_steps = int(getattr(budget, "max_steps", 8))

        draft = rule_plan(text, catalog, self.deps.rules)
        if draft is not None:
            self._emit(writer, EventType.PLAN_DEGRADED, {"reason": "rule_fast_path"}, request_id)

        planning_version = self.deps.stage_versions.get("planning", "llm")
        if draft is None and planning_version == "rules":
            draft = rule_plan(text, catalog, self.deps.rules)
            self._emit(writer, EventType.PLAN_DEGRADED, {"reason": "planning_stage_is_rules"}, request_id)

        result: PlanningResult | None = None
        if draft is None:
            attempts = int(getattr(budget, "max_plan_attempts", 3))
            for attempt in range(1, attempts + 1):
                began = time.perf_counter()
                result = llm_plan(
                    self.deps.model,
                    catalog,
                    text,
                    max_steps=max_steps,
                    memory_digest=self._memory_digest(request_id),
                )
                self._model_called(writer, request_id, "planning", began)
                if result is None:
                    continue
                if result.kind == "clarify":
                    # 澄清是"补输入"不是"改计划"：**不关闭 planning 阶段**，
                    # 用户回答后从同一阶段继续（阶段仍只有一对）。
                    self._emit_clarify(writer, request_id, result)
                    return None
                if result.plan is None:
                    continue
                issues = check_draft(result.plan, catalog, max_steps=max_steps)
                self._emit(
                    writer,
                    EventType.PLAN_PROPOSED,
                    {
                        "plan": _draft_to_payload(result.plan),
                        "plan_hash": _draft_hash(result.plan),
                        "attempt": attempt,
                    },
                    request_id,
                )
                if not issues:
                    draft = result.plan
                    break
                self._emit(
                    writer,
                    EventType.PLAN_REJECTED,
                    {"attempt": attempt, "issues": issues, "plan_hash": _draft_hash(result.plan)},
                    request_id,
                )

        if draft is None:
            draft = rule_plan(text, catalog, self.deps.rules)
            if draft is None:
                self._close_stage(writer, request_id, "planning", ok=False)
                return None
            self._emit(writer, EventType.PLAN_DEGRADED, {"reason": "llm_exhausted"}, request_id)

        frozen = self._freeze(draft, version=1)
        self._emit_frozen(writer, request_id, frozen, EventType.PLAN_FROZEN, kind="")
        self._close_stage(writer, request_id, "planning", ok=True)
        return frozen

    # ======================================================= stage 2 execute ==
    def _run_plan(
        self,
        request_id: str,
        writer: Writer,
        plan: FrozenPlan,
        *,
        text: str,
        approved: frozenset[str],
        revisions: int,
    ) -> PesOutcome:
        already = frozenset(self._view(request_id).passed_steps())
        self._open_stage(writer, request_id, "executing")
        outcome = self._execute(request_id, writer, plan, already=already, approved=approved)

        while outcome.replan_for is not None and revisions < self.deps.policy.max_revisions:
            revisions += 1
            revised = self._replan(request_id, writer, plan, outcome, text=text, version=plan.version + 1)
            if revised is None:
                break
            plan = revised
            already = frozenset(self._view(request_id).passed_steps())
            outcome = self._execute(request_id, writer, plan, already=already, approved=approved)

        if outcome.suspended is not None:
            return PesOutcome(
                request_id=request_id,
                status="waiting_human",
                view=self._view(request_id),
                approval_id=outcome.suspended.approval_id,
            )
        if outcome.cancelled:
            self._close_stage(writer, request_id, "executing", ok=False)
            return PesOutcome(request_id=request_id, status="cancelled", view=self._view(request_id))
        if outcome.failed:
            self._close_stage(writer, request_id, "executing", ok=False)
            return self._fail(request_id, writer, outcome.reason or "execution_failed")
        if outcome.replan_for is not None:
            # 修订预算用尽，或修订没能产出一份可用计划 → 按失败收口。
            # 不允许"步骤挂了但 run 显示 completed"。
            self._close_stage(writer, request_id, "executing", ok=False)
            info = outcome.replan_for
            return self._fail(
                request_id,
                writer,
                f"replan_unavailable: {info.step_id}:{info.failure_class}:{info.error_code or 'assertion'}",
                step_id=info.step_id,
            )

        self._close_stage(writer, request_id, "executing", ok=True)
        return self._summarize_phase(request_id, writer, plan, outcome)

    def _execute(
        self,
        request_id: str,
        writer: Writer,
        plan: FrozenPlan,
        *,
        already: frozenset[str],
        approved: frozenset[str],
    ) -> ExecutionOutcome:
        workspace = self.deps.root / "ws" / request_id
        executor = Executor(
            self.deps.registry,
            self.deps.artifacts,
            writer,
            workspace=workspace,
            budget=self.deps.config.budget,
        )
        execution = Execution(
            executor=executor,
            verifier=Verifier(),
            registry=self.deps.registry,
            writer=writer,
            policy=self.deps.policy,
            auto_approve=frozenset(getattr(self.deps.config.budget, "auto_approve_tools", ()) or ()),
            cancel=self.deps.cancel_events.get(request_id),
        )
        return execution.run(request_id, plan, already_passed=already, approved=approved)

    def _replan(
        self,
        request_id: str,
        writer: Writer,
        plan: FrozenPlan,
        outcome: ExecutionOutcome,
        *,
        text: str,
        version: int,
    ) -> FrozenPlan | None:
        """有界修订：把失败事实交给 Planning 重写一次（≤max_revisions）。"""
        info = outcome.replan_for
        if info is None:
            return None
        hint = (
            f"\n\n## 上一版计划的失败（必须据此修正）\n"
            f"步骤 {info.step_id} 失败：{info.failure_class} / {info.error_code or '断言不满足'}\n"
            f"损伤深度 {info.damage:.2f} ≥ 阈值 {info.threshold:.2f}，整计划需要修订。\n"
            f"旧计划：{_draft_lines(plan)}"
        )
        began = time.perf_counter()
        result = llm_plan(
            self.deps.model,
            self.deps.catalog,
            (text or "") + hint,
            max_steps=int(getattr(self.deps.config.budget, "max_steps", 8)),
        )
        self._model_called(writer, request_id, "executing", began)
        max_steps = int(getattr(self.deps.config.budget, "max_steps", 8))
        draft = result.plan if result is not None and result.kind == "plan" else None
        if draft is None or check_draft(draft, self.deps.catalog, max_steps=max_steps):
            return None
        revised = self._freeze(draft, version=version)
        self._emit_frozen(
            writer,
            request_id,
            revised,
            EventType.PLAN_REVISED,
            kind=str(info.decision),
            invalidated=sorted(self._downstream(plan, info.step_id)),
            damage=info.damage,
        )
        return revised

    # ===================================================== stage 3 summarize ==
    def _summarize_phase(
        self,
        request_id: str,
        writer: Writer,
        plan: FrozenPlan,
        outcome: ExecutionOutcome,
    ) -> PesOutcome:
        self._open_stage(writer, request_id, "summarizing")
        # 事实源必须是**事件流**，不是本次执行的 outcome：审批挂起会中断执行，
        # 恢复后的 outcome 只含恢复后跑过的步骤，用它收口会丢掉挂起前的步骤事实。
        results = self._results_from_events(request_id)
        version = self.deps.stage_versions.get("summarizing", "llm")
        summary: Summary
        if version == "template":
            summary = template_summary(plan, results)
        else:
            began = time.perf_counter()
            summary = llm_summary(self.deps.model, plan, results)
            self._model_called(writer, request_id, "summarizing", began)

        sourced, inferred = summary.counts()
        self._emit(
            writer,
            EventType.SUMMARY_RENDERED,
            {
                "generated_by": summary.generated_by,
                "sourced_count": sourced,
                "inferred_count": inferred,
                "chars": len(summary.conclusion),
                "evidence_seqs": [
                    f"step:{r.ref.split(':', 1)[1]}" for r in summary.reasons if r.kind == "sourced" and r.ref
                ],
                "conclusion": summary.conclusion,
                "reasons": [{"text": r.text, "kind": r.kind, "ref": r.ref} for r in summary.reasons],
                "fallback_reason": summary.fallback_reason,
            },
            request_id,
        )

        if plan.has_side_effect():
            payload = {
                "request_id": request_id,
                "conclusion": summary.conclusion,
                "steps": [
                    {"key": s.id, "tool": s.tool, "ok": (o := results.get(s.id)) is not None and o.ok}
                    for s in plan.steps
                ],
            }
            digest = self.deps.state.commit(request_id, "content_status", payload)
            self._emit(
                writer,
                EventType.WRITEBACK_COMMITTED,
                {"target": "content_status", "payload_digest": digest},
                request_id,
            )

        self._close_stage(writer, request_id, "summarizing", ok=True)
        self._emit(
            writer,
            EventType.RUN_COMPLETED,
            {
                "result": {
                    "run_id": request_id,
                    "verdict": "completed",
                    "summary": summary.conclusion,
                    "plan_version": plan.version,
                    "steps": [
                        {"id": s.id, "tool": s.tool, "ok": (o := results.get(s.id)) is not None and o.ok}
                        for s in plan.steps
                    ],
                }
            },
            request_id,
        )
        return PesOutcome(request_id=request_id, status="completed", view=self._view(request_id))

    # =============================================================== helpers ==
    def _freeze(self, draft: PlanDraft, *, version: int) -> FrozenPlan:
        specs = {spec.name: spec for spec in self.deps.registry.specs()}
        return freeze(
            draft,
            self.deps.catalog,
            specs=specs,
            tool_snapshot=tuple(self.deps.registry.specs()),
            tool_snapshot_hash=snapshot_tools(self.deps.registry.specs()),
            version=version,
        )

    def _emit_frozen(
        self,
        writer: Writer,
        request_id: str,
        plan: FrozenPlan,
        event_type: EventType,
        *,
        kind: str,
        invalidated: Sequence[str] = (),
        damage: float = 0.0,
    ) -> None:
        payload: dict[str, Any] = {
            "plan": plan.plan_dict(),
            "plan_hash": plan.digest,
            "version": plan.version,
            "capability_snapshot": {name: cap.to_dict() for name, cap in plan.capability_snapshot.items()},
            "tool_snapshot": plan.tool_snapshot_hash,
            "rationale": plan.draft.rationale,
            "degraded": plan.draft.degraded,
        }
        if event_type is EventType.PLAN_REVISED:
            payload.update({"kind": kind, "invalidated": list(invalidated), "damage": damage})
        self._emit(writer, event_type, payload, request_id)

    def _open_stage(self, writer: Writer, request_id: str, stage: str) -> bool:
        """阶段开始。若该阶段已在挂起前开过且未收口，则不重复开（阶段各一次）。"""
        view = self._view(request_id)
        state = view.stages.get(stage) or {}
        if state.get("started_at") and "duration_ms" not in state:
            return False
        self._emit(
            writer,
            EventType.STAGE_STARTED,
            {"stage": stage, "stage_version": self.deps.stage_versions.get(stage, "llm")},
            request_id,
        )
        return True

    def _close_stage(self, writer: Writer, request_id: str, stage: str, *, ok: bool) -> None:
        state = self._view(request_id).stages.get(stage) or {}
        if "duration_ms" in state:
            return
        started = float(state.get("started_at") or time.time())
        self._emit(
            writer,
            EventType.STAGE_FINISHED,
            {
                "stage": stage,
                "stage_version": self.deps.stage_versions.get(stage, "llm"),
                "duration_ms": int((time.time() - started) * 1000),
                "ok": ok,
            },
            request_id,
        )

    def _model_called(self, writer: Writer, request_id: str, stage: str, began: float) -> None:
        self._emit(
            writer,
            EventType.MODEL_CALLED,
            {
                "purpose": stage,
                "tokens_in": 0,
                "tokens_out": 0,
                "duration_ms": int((time.perf_counter() - began) * 1000),
            },
            request_id,
        )

    def _emit_clarify(self, writer: Writer, request_id: str, result: PlanningResult) -> None:
        clarify = result.clarify
        if clarify is None:
            return
        self._emit(
            writer,
            EventType.CLARIFY_ASKED,
            {
                "round": 1,
                "kind": "pes_clarify",
                "questions": [{"slot": "input", "text": clarify.question, "options": list(clarify.options)}],
            },
            request_id,
        )

    def _fail(self, request_id: str, writer: Writer, reason: str, *, step_id: str = "") -> PesOutcome:
        self._emit(writer, EventType.RUN_FAILED, {"reason": reason}, request_id, step_id=step_id or None)
        return PesOutcome(request_id=request_id, status="failed", view=self._view(request_id), reasons=(reason,))

    def _view(self, request_id: str) -> RequestView:
        return project(self.deps.store.read(run_id=request_id))

    def _emit(
        self,
        writer: Writer,
        event_type: EventType,
        payload: dict[str, Any],
        request_id: str,
        *,
        step_id: str | None = None,
    ) -> None:
        writer.emit(event_type, payload, run_id=request_id, step_id=step_id)

    def _results_from_events(self, request_id: str) -> dict[str, StepOutcome]:
        """把事件流里所有 `step.finished` 还原成 StepOutcome（跨挂起不丢步）。"""
        results: dict[str, StepOutcome] = {}
        for event in self.deps.store.read(run_id=request_id):
            if event.type is not EventType.STEP_FINISHED:
                continue
            step_id = str(event.payload.get("step_id") or "")
            if not step_id:
                continue
            results[step_id] = StepOutcome(
                ok=event.payload.get("status") == "ok",
                observations=dict(event.payload.get("observations") or {}),
                artifact_refs=tuple(event.payload.get("artifact_refs") or ()),
                error_code=event.payload.get("error_code"),
                error_message=str(event.payload.get("error_message") or ""),
                attempt=int(event.payload.get("attempt") or 1),
            )
        return results

    def _memory_digest(self, request_id: str) -> str:
        events = self.deps.store.read(run_id=request_id)
        if not events:
            return ""
        session_id = events[0].session_id
        items = self.deps.state.session_get(session_id)
        if not items:
            return ""
        return "\n".join(f"- {k}: {v}" for k, v in list(items.items())[:10])

    def _env(self) -> dict[str, Any]:
        """run.started.env：本次运行的装配指纹（内容自由，用于回放对账）。"""
        cfg = self.deps.config
        return {
            "policy": "pes-v2",
            "stages": dict(self.deps.stage_versions),
            "max_steps": int(getattr(getattr(cfg, "budget", None), "max_steps", 8)),
        }

    def _downstream(self, plan: FrozenPlan, step_id: str) -> set[str]:
        graph = {s.id: set(s.depends_on) for s in plan.steps}
        affected = {step_id}
        changed = True
        while changed:
            changed = False
            for key, deps in graph.items():
                if key not in affected and deps & affected:
                    affected.add(key)
                    changed = True
        return affected


# --------------------------------------------------------------------------- #
# 小工具
# --------------------------------------------------------------------------- #
def request_id_owner(request_id: str) -> str:
    return request_id


def _bucket(request_id: str) -> int:
    return int(digest_of({"request_id": request_id})[:8], 16) % 100


def _draft_hash(draft: PlanDraft) -> str:
    from .types import plan_digest

    return plan_digest(draft)


def _draft_to_payload(draft: PlanDraft) -> dict[str, Any]:
    return {
        "tasks": [
            {"key": t.key, "capability": t.capability, "args": t.args, "depends_on": list(t.depends_on), "note": t.note}
            for t in draft.tasks
        ],
        "rationale": draft.rationale,
        "degraded": draft.degraded,
    }


def _draft_lines(plan: FrozenPlan) -> str:
    return "；".join(f"{s.id}:{s.tool}({s.args})" for s in plan.steps)


def _pending_approval(events: list[Any], approval_id: str) -> dict[str, Any] | None:
    for event in events:
        if event.type is EventType.APPROVAL_REQUESTED and event.payload.get("token") == approval_id:
            for other in events:
                if other.type is EventType.APPROVAL_RECEIVED and other.payload.get("token") == approval_id:
                    return None
            return dict(event.payload)
    return None


def _current_plan(events: list[Any]) -> FrozenPlan | None:
    plan: FrozenPlan | None = None
    for event in events:
        if event.type in (EventType.PLAN_FROZEN, EventType.PLAN_REVISED):
            plan = frozen_from_payload(dict(event.payload))
    return plan


def _revisions(events: list[Any]) -> list[Any]:
    return [e for e in events if e.type is EventType.PLAN_REVISED]
