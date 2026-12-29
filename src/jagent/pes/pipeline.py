"""PesPipeline：三段式编排。**唯一冻结/修订计划的地方。**

    POST /requests
      ├─ Stage 1 Planning   规则快路径 → LLM → 校验 → 冻结
      ├─ Stage 2 Execute    拓扑执行 · 审批挂起 · 阈值承诺
      └─ Stage 3 Summarize  结论 + 理由 + 条件写回

一次请求一次三段式；澄清是"补输入"不是"改计划"，所以它留在 planning 里等。
"""

from __future__ import annotations

import json
import os
import threading
import time
import uuid
from collections.abc import Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

from .capability import CapabilityCatalog
from .commitment import downstream_steps
from .contracts import (
    EventType,
    StepOutcome,
    digest_of,
)
from .conversation_memory import (
    compress_conversation,
    format_conversation_digest,
    project_conversation_turns,
    should_compress,
)
from .delivery import collect_delivery_documents
from .execute import SESSION_REUSABLE_APPROVAL_TOOLS, Execution, ExecutionOutcome
from .harness.artifacts import ArtifactStore
from .harness.cache import ReadOnlyToolCache
from .harness.contract_snapshot import snapshot as snapshot_tools
from .harness.executor import Executor
from .harness.observed_schemas import ObservedSchemaStore
from .harness.registry import ToolRegistry
from .harness.store import EventStore
from .harness.verify import Verifier
from .harness.writer import Writer
from .llm_text import clip
from .model import ModelCallFailed, OpenAICompatibleModel
from .planning import check_draft, freeze, llm_plan, remaining_capability_index, rule_plan
from .ports import ModelPort, ModelReply, ModelUnavailable
from .projection import RequestView, frozen_from_payload, project
from .reference_check import REFERENCE_POLICY, reference_issues
from .skills import SkillStore
from .state import PesState
from .summarize import SUMMARY_SCOPES, llm_summary, template_summary
from .types import CommitmentPolicy, FrozenPlan, PlanDraft, PlanningResult, Summary
from .user_memory import UserMemoryStore, detect_explicit_memory, extract_memory_candidates


@dataclass(frozen=True)
class RequestSpec:
    text: str
    session_id: str
    pipeline: str = "system"
    tenant_id: str = "default"
    request_id: str = ""
    #: E5：上一轮 Checkpoint 的有界纯文本；由 Planning 放入不可信数据围栏。
    context: str = ""
    #: E5 Job 共享工作区相对数据根的路径（空 = 旧行为 root/ws/<request_id>）。
    workspace_rel: str = ""
    #: E5：Job Epoch 关闭通用 session memory 读写，只使用 Job 自己的任务记忆。
    use_session_memory: bool = True
    #: "request"=面向用户的普通结果；"epoch_delta"=Job 单轮局部事实，不代表累计进度。
    summary_scope: str = "request"
    #: 跨会话用户长期记忆隔离键（默认 "default"，预留多用户）。
    user_id: str = "default"


@dataclass
class PesOutcome:
    request_id: str
    status: str  # completed | failed | waiting_human | needs_input | cancelled
    view: RequestView
    approval_id: str = ""
    question: str = ""
    reasons: tuple[str, ...] = ()
    needs_more_epochs: bool = False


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
    #: 从真实观测学到的输出结构：只做 Planning 的提示与引用校验，不参与判定。
    observed_schemas: ObservedSchemaStore = field(default_factory=lambda: ObservedSchemaStore("observed_schemas.json"))
    #: 装配时的模型名（`run.started.env.model`）：按模型统计误拒率/AB 对比要用。
    model_name: str = ""
    #: 进程级只读工具 TTL 缓存（跨步/重规划复用外部只读查询）。
    tool_cache: ReadOnlyToolCache | None = None
    #: 跨会话用户长期记忆存储（按 user_id 隔离）。
    user_memory: UserMemoryStore | None = None
    #: 程序性记忆：可复用技能 SOP 存储。
    skills: SkillStore | None = None


class PesPipeline:
    """三段式编排器。除 `cancel_events`（进程级句柄表）外不持请求状态。"""

    def __init__(self, *, deps: PipelineDeps) -> None:
        self.deps = deps
        #: 正在执行的请求。取消要区分"有人在跑"（协作收口）与"没人跑"（直接收口）。
        self._running: set[str] = set()
        self._running_lock = threading.Lock()
        self._approval_timers: dict[str, threading.Timer] = {}
        self._approval_timers_lock = threading.Lock()

    def close(self) -> None:
        """取消全部挂起的审批超时定时器，防止进程/测试关闭后后台回调误触。"""
        with self._approval_timers_lock:
            timers = list(self._approval_timers.values())
            self._approval_timers.clear()
        for timer in timers:
            timer.cancel()

    def _cancel_approval_timer(self, request_id: str) -> None:
        with self._approval_timers_lock:
            timer = self._approval_timers.pop(request_id, None)
        if timer is not None:
            timer.cancel()

    # ================================================================ handle ==
    def handle(self, spec: RequestSpec) -> PesOutcome:
        if spec.summary_scope not in SUMMARY_SCOPES:
            raise ValueError(f"summary_scope must be one of {sorted(SUMMARY_SCOPES)}, got {spec.summary_scope!r}")
        request_id = spec.request_id.strip() or ("req_" + uuid.uuid4().hex[:12])
        writer = Writer(self.deps.store, spec.session_id)
        workspace = self._workspace_dir(spec.workspace_rel, request_id)
        workspace.mkdir(parents=True, exist_ok=True)
        self.deps.cancel_events[request_id] = threading.Event()
        self._enter_running(request_id)
        try:
            self._emit(
                writer,
                EventType.RUN_STARTED,
                {"run_id": request_id, "kind": "pes", "env": self._env()},
                request_id,
            )
            context_payload: dict[str, Any] = {
                "request_id": request_id,
                "session_id": spec.session_id,
                "pipeline": spec.pipeline,
                "tenant_id": spec.tenant_id,
                "stage_versions": dict(self.deps.stage_versions),
                "ab_bucket": _bucket(request_id),
                "text_hash": digest_of({"text": spec.text})[:16],
                # 会话/消息投影需要原文；本地单用户，按需读，不进日志。
                "text": spec.text,
            }
            if spec.context:
                context_payload["continuation_context"] = spec.context
            if spec.workspace_rel:
                context_payload["workspace_rel"] = spec.workspace_rel
            if not spec.use_session_memory:
                context_payload["use_session_memory"] = False
            if spec.summary_scope != "request":
                context_payload["summary_scope"] = spec.summary_scope
            if spec.user_id and spec.user_id != "default":
                context_payload["user_id"] = spec.user_id
            self._emit(writer, EventType.CONTEXT_CREATED, context_payload, request_id)
            if self.deps.user_memory is not None:
                explicit = detect_explicit_memory(spec.text)
                if explicit:
                    self.deps.user_memory.add(
                        explicit,
                        user_id=spec.user_id,
                        kind="semantic",
                        source="explicit_chat",
                        status="active",
                    )

            plan = self._planning_phase(request_id, writer, spec.text)
            if plan is None:
                if self._cancel_requested(request_id):
                    return self._settle_cancelled(request_id, writer)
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
        finally:
            self._leave_running(request_id)

    # ================================================================ decide ==
    def decide(self, request_id: str, *, approval_id: str, decision: str, delta: str = "") -> PesOutcome:
        """人工决定 → 恢复续跑（计划已在事件里，不重算）。"""
        self._cancel_approval_timer(request_id)
        self._enter_running(request_id)
        try:
            return self._decide_locked(request_id, approval_id=approval_id, decision=decision, delta=delta)
        finally:
            self._leave_running(request_id)

    def _decide_locked(self, request_id: str, *, approval_id: str, decision: str, delta: str = "") -> PesOutcome:
        events = self.deps.store.read(run_id=request_id)
        if not events:
            raise KeyError(request_id)
        view = project(events)
        if view.terminal or view.status != "waiting_human":
            raise ValueError(f"run {request_id} is not waiting for approval (status={view.status})")
        writer = Writer.from_events(self.deps.store, events)

        approval = _pending_approval(events, approval_id)
        if approval is None:
            raise KeyError(f"approval {approval_id}")

        approved_ok = decision in ("approve", "approved", "yes")
        if approved_ok and _approval_payload_changed(events, approval):
            # 批准的是 A、要执行的是 B：拒绝恢复，并把这次拒绝落成事实。
            self._emit(
                writer,
                EventType.APPROVAL_RECEIVED,
                {"token": approval_id, "decision": "approved", "delta": delta},
                request_id,
            )
            self._emit(
                writer,
                EventType.APPROVAL_RESOLVED,
                {"token": approval_id, "applied": False, "reason": "payload_mismatch"},
                request_id,
            )
            return self._fail(request_id, writer, "approval_payload_mismatch")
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

        # 会话级授权：仅对白名单工具记住这次人工批准，后续调用不再逐次挂起。
        # step.gated 仍是硬闸门；其他不可逆工具不继承本授权。
        tool = str(approval.get("tool") or "")
        session_id = str(events[0].session_id or "")
        if tool in SESSION_REUSABLE_APPROVAL_TOOLS and session_id:
            self.deps.state.grant_session_tool(
                session_id,
                tool,
                request_id=request_id,
                approval_id=approval_id,
            )

        self._emit(writer, EventType.RUN_RESUMED, {"from_seq": events[-1].seq}, request_id)

        plan = _current_plan(events)
        if plan is None:
            return self._fail(request_id, writer, "plan_missing")
        step_id = str(approval.get("step_id") or "")
        return self._run_plan(
            request_id,
            writer,
            plan,
            text=_request_text(events),
            approved=frozenset({step_id}),
            revisions=len(_revisions(events)),
        )

    # ================================================================ answer ==
    def answer(self, request_id: str, *, text: str) -> PesOutcome:
        """回答澄清：把补充后的任务描述重新交给 Planning，仍在同一个请求里。"""
        events = self.deps.store.read(run_id=request_id)
        if not events:
            raise KeyError(request_id)
        view = project(events)
        if view.terminal or view.status != "needs_input":
            raise ValueError(f"run {request_id} is not waiting for clarification (status={view.status})")
        writer = Writer.from_events(self.deps.store, events)
        self._enter_running(request_id)
        try:
            plan = self._planning_phase(request_id, writer, text)
            if plan is None:
                if self._cancel_requested(request_id):
                    return self._settle_cancelled(request_id, writer)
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
        finally:
            self._leave_running(request_id)

    # ================================================================ cancel ==
    def cancel(self, request_id: str, reason: str = "user cancelled") -> None:
        """请求取消：先落**非终态**的取消请求，再由执行体在阶段边界收口。

        没有执行体在跑（等人工 / 已挂起 / 规划已结束）时，由调用方直接收口；
        否则执行体收口会产生 `stage.finished` 落在终态之后（B2）。重复取消是幂等的。
        """
        self._cancel_approval_timer(request_id)
        events = self.deps.store.read(run_id=request_id)
        if not events:
            return
        view = self._view(request_id)
        if view.terminal:
            return
        writer = Writer.from_events(self.deps.store, events)
        if not view.cancel_requested:
            self._emit(writer, EventType.CANCEL_REQUESTED, {"reason": reason}, request_id)
        event = self.deps.cancel_events.get(request_id)
        if event is not None:
            event.set()
        with self._running_lock:
            live = request_id in self._running
        if not live:
            self._emit(writer, EventType.RUN_CANCELLED, {"reason": reason}, request_id)
            self.deps.cancel_events.pop(request_id, None)

    def expire_stale_approval(self, request_id: str, *, now: float | None = None) -> bool:
        """若运行处于 waiting_human 且审批已过 expires_at，则自动拒绝并取消运行。"""
        with self._running_lock:
            if request_id in self._running:
                return False
        events = self.deps.store.read(run_id=request_id)
        if not events:
            return False
        view = project(events)
        if view.terminal or view.status != "waiting_human":
            return False
        pending = next((a for a in view.approvals if not a.get("decision")), None)
        if pending is None:
            return False
        expires_at = float(pending.get("expires_at") or 0)
        if expires_at <= 0 or (time.time() if now is None else now) < expires_at:
            return False
        writer = Writer.from_events(self.deps.store, events)
        self._emit(
            writer,
            EventType.APPROVAL_RECEIVED,
            {"token": str(pending.get("token") or ""), "decision": "rejected", "delta": "approval_timeout"},
            request_id,
        )
        self._close_stage(writer, request_id, "executing", ok=False)
        self._emit(writer, EventType.RUN_CANCELLED, {"reason": "approval_timeout"}, request_id)
        self.deps.cancel_events.pop(request_id, None)
        return True

    def expire_all_stale_approvals(self, *, now: float | None = None) -> int:
        """启动或巡检时清理所有已超时的 waiting_human 历史运行。"""
        run_ids: list[str] = []
        seen: set[str] = set()
        for event in self.deps.store.read():
            rid = str(event.payload.get("run_id") or "")
            if rid and rid not in seen:
                seen.add(rid)
                run_ids.append(rid)
        expired = 0
        for rid in run_ids:
            if self.expire_stale_approval(rid, now=now):
                expired += 1
        return expired

    def _schedule_approval_timeout(self, request_id: str, view: RequestView) -> None:
        pending = next((a for a in view.approvals if not a.get("decision")), None)
        if pending is None:
            return
        expires_at = float(pending.get("expires_at") or 0)
        if expires_at <= 0:
            return
        self._cancel_approval_timer(request_id)
        delay = max(0.2, expires_at - time.time())
        timer = threading.Timer(delay, self._on_approval_timer, args=(request_id,))
        timer.daemon = True
        with self._approval_timers_lock:
            self._approval_timers[request_id] = timer
        timer.start()

    def _on_approval_timer(self, request_id: str) -> None:
        with self._approval_timers_lock:
            self._approval_timers.pop(request_id, None)
        try:
            self.expire_stale_approval(request_id)
        except Exception:  # noqa: BLE001
            return

    # ------------------------------------------------------------ 运行时状态 --
    def _enter_running(self, request_id: str) -> None:
        with self._running_lock:
            self._running.add(request_id)

    def _leave_running(self, request_id: str) -> None:
        with self._running_lock:
            self._running.discard(request_id)

    def _cancel_requested(self, request_id: str) -> bool:
        event = self.deps.cancel_events.get(request_id)
        return bool(event is not None and event.is_set())

    def _settle_cancelled(self, request_id: str, writer: Writer, reason: str = "user cancelled") -> PesOutcome:
        """取消的唯一落盘点：调用方已关闭阶段，这里只写终态。"""
        self._emit(writer, EventType.RUN_CANCELLED, {"reason": reason}, request_id)
        self.deps.cancel_events.pop(request_id, None)
        return PesOutcome(request_id=request_id, status="cancelled", view=self._view(request_id))

    # ========================================================== stage 1 plan ==
    def _initial_disclosure(
        self,
        *,
        seed_names: Sequence[str] = (),
        skill_caps: Sequence[str] = (),
    ) -> tuple[CapabilityCatalog, tuple[str, ...] | None]:
        """大目录仅先展开核心能力 + 种子 + 技能命中能力；小目录直接全量展开。"""
        catalog = self.deps.catalog
        threshold = int(getattr(self.deps.config.budget, "tool_disclosure_threshold", 20))
        if len(catalog) <= threshold:
            return catalog, None
        names = set(catalog.core_names())
        names.update(name for name in seed_names if name in catalog)
        names.update(name for name in skill_caps if name in catalog)
        visible = tuple(sorted(names))
        return catalog.subset(visible), visible

    def _expand_visible(
        self,
        visible_names: tuple[str, ...] | None,
        requested: Sequence[str],
    ) -> tuple[CapabilityCatalog, tuple[str, ...] | None, bool]:
        """按 Planner 请求将未展开能力合并进当前可见子目录。"""
        catalog = self.deps.catalog
        if visible_names is None:
            return catalog, None, False
        max_add = max(1, int(getattr(self.deps.config.budget, "tool_disclosure_max", 12)))
        merged = set(visible_names)
        added = 0
        for raw in requested:
            name = catalog.canonical_name(raw)
            if name in catalog and name not in merged:
                merged.add(name)
                added += 1
                if added >= max_add:
                    break
        if added == 0:
            return catalog.subset(visible_names), visible_names, False
        updated = tuple(sorted(merged))
        return catalog.subset(updated), updated, True

    def _remaining_index_for(self, visible_names: tuple[str, ...] | None) -> str:
        if visible_names is None:
            return ""
        summary_chars = int(getattr(self.deps.config.budget, "tool_disclosure_summary_chars", 160))
        return remaining_capability_index(self.deps.catalog, visible_names, summary_chars=summary_chars)

    def _planning_phase(self, request_id: str, writer: Writer, text: str) -> FrozenPlan | None:
        """第一段：规则快路径 → 模型（含重试）→ 降级 → 冻结。"""
        self._open_stage(writer, request_id, "planning")
        if self._cancel_requested(request_id):
            self._close_stage(writer, request_id, "planning", ok=False)
            return None
        max_steps = int(getattr(self.deps.config.budget, "max_steps", 8))
        draft = self._rule_draft(writer, request_id, text)
        frozen: FrozenPlan | None = None
        if draft is None:
            planned = self._model_plan_drafts(request_id, writer, text, max_steps=max_steps)
            if planned is None:
                return None
            draft, frozen = planned

        if draft is None:
            draft = self._fallback_draft(writer, request_id, text)
            if draft is None:
                self._close_stage(writer, request_id, "planning", ok=False)
                return None

        if frozen is None:
            frozen = self._freeze(draft, version=1)
        self._emit_frozen(writer, request_id, frozen, EventType.PLAN_FROZEN, kind="")
        self._close_stage(writer, request_id, "planning", ok=True)
        return frozen

    def _model_plan_drafts(
        self, request_id: str, writer: Writer, text: str, *, max_steps: int
    ) -> tuple[PlanDraft | None, FrozenPlan | None] | None:
        """模型规划 + 按需发现 + 重试；返回 None 表示取消或澄清已在此处收口。"""
        attempts = int(getattr(self.deps.config.budget, "max_plan_attempts", 3))
        skills_digest, skill_caps = self._match_skills(request_id, text)
        visible_catalog, visible_names = self._initial_disclosure(skill_caps=skill_caps)
        retry_issues: list[dict[str, Any]] = []
        discover_rounds = 0
        attempt = 0
        while attempt < attempts:
            began = time.perf_counter()
            captured: list[ModelReply] = []
            result = llm_plan(
                self.deps.model,
                visible_catalog,
                text,
                max_steps=max_steps,
                memory_digest=self._memory_digest(request_id),
                user_memory_digest=self._user_memory_digest(request_id, text),
                skills_digest=skills_digest,
                retry_issues=retry_issues,
                output_schemas=self.deps.observed_schemas.describe(allowed_tools=_visible_tool_names(visible_catalog)),
                capability_index=self._remaining_index_for(visible_names),
                checkpoint_context=self._request_context(request_id),
                multi_epoch=(self._summary_scope(request_id) == "epoch_delta"),
                on_reply=captured.append,
            )
            self._model_called(
                writer,
                request_id,
                "planning",
                began,
                captured[0] if captured else None,
                disclosed=visible_names,
            )
            if self._cancel_requested(request_id):
                self._close_stage(writer, request_id, "planning", ok=False)
                return None
            if result is not None and result.kind == "discover":
                if discover_rounds < 2:
                    visible_catalog, visible_names, added = self._expand_visible(
                        visible_names, result.requested_capabilities
                    )
                    if added:
                        discover_rounds += 1
                        continue
                attempt += 1
                retry_issues = [{"code": "discover_exhausted", "detail": "请基于当前已展开能力直接输出 plan。"}]
                continue
            attempt += 1
            if result is None:
                retry_issues = _unparseable_retry_issues(captured) or retry_issues
                continue
            if result.kind == "clarify":
                # 澄清是"补输入"不是"改计划"：**不关闭 planning 阶段**，
                # 用户回答后从同一阶段继续（阶段仍只有一对）。
                self._emit_clarify(writer, request_id, result)
                return None
            if result.plan is None:
                continue
            candidate, rejected = self._accept_draft(
                writer, request_id, result.plan, attempt=attempt, max_steps=max_steps
            )
            if candidate is not None:
                return result.plan, candidate
            retry_issues = rejected
            if visible_names is not None:
                named = [self.deps.catalog.canonical_name(task.capability) for task in result.plan.tasks]
                visible_catalog, visible_names, _ = self._expand_visible(visible_names, named)
        return None, None

    def _rule_draft(self, writer: Writer, request_id: str, text: str) -> PlanDraft | None:
        """规则快路径（H3）：命中即用，不进入模型循环。"""
        draft = rule_plan(text, self.deps.catalog, self.deps.rules)
        if draft is not None:
            self._emit(writer, EventType.PLAN_DEGRADED, {"reason": "rule_fast_path"}, request_id)
            return draft
        if self.deps.stage_versions.get("planning", "llm") == "rules":
            draft = rule_plan(text, self.deps.catalog, self.deps.rules)
            self._emit(writer, EventType.PLAN_DEGRADED, {"reason": "planning_stage_is_rules"}, request_id)
            return draft
        return None

    def _accept_draft(
        self, writer: Writer, request_id: str, plan: PlanDraft, *, attempt: int, max_steps: int
    ) -> tuple[FrozenPlan | None, list[dict[str, Any]]]:
        """一次草案的判定：落 `plan.proposed`；通过则冻结，否则落 `plan.rejected`。"""
        issues = check_draft(plan, self.deps.catalog, max_steps=max_steps)
        self._emit(
            writer,
            EventType.PLAN_PROPOSED,
            {"plan": _draft_to_payload(plan), "plan_hash": _draft_hash(plan), "attempt": attempt},
            request_id,
        )
        if not issues:
            candidate = self._freeze(plan, version=1)
            issues = reference_issues(candidate, self._tool_schemas(), self._tool_specs())
            if not issues:
                return candidate, []
        self._emit(
            writer,
            EventType.PLAN_REJECTED,
            {"attempt": attempt, "issues": issues, "plan_hash": _draft_hash(plan)},
            request_id,
        )
        return None, [item for item in issues if isinstance(item, dict)]

    def _fallback_draft(self, writer: Writer, request_id: str, text: str) -> PlanDraft | None:
        """模型用尽（或一直拿不到计划）后的最后一条规则路径。"""
        draft = rule_plan(text, self.deps.catalog, self.deps.rules)
        if draft is None:
            return None
        self._emit(writer, EventType.PLAN_DEGRADED, {"reason": "llm_exhausted"}, request_id)
        return draft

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
        self._learn_observation_schemas(plan, outcome)

        while outcome.replan_for is not None and revisions < self.deps.policy.max_revisions:
            revisions += 1
            prev_steps = {s.id: (s.tool, digest_of(dict(s.args or {}))) for s in plan.steps}
            revised = self._replan(request_id, writer, plan, outcome, text=text, version=plan.version + 1)
            if revised is None:
                break
            plan = revised
            # H4 不变量：replan 若改写了已批准步骤的 tool 或 args，必须撤销该步旧批准并重新审批。
            approved = frozenset(
                s.id
                for s in plan.steps
                if s.id in approved and prev_steps.get(s.id) == (s.tool, digest_of(dict(s.args or {})))
            )
            already = frozenset(self._view(request_id).passed_steps())
            outcome = self._execute(request_id, writer, plan, already=already, approved=approved)
            self._learn_observation_schemas(plan, outcome)

        if outcome.suspended is not None:
            waiting_view = self._view(request_id)
            self._schedule_approval_timeout(request_id, waiting_view)
            return PesOutcome(
                request_id=request_id,
                status="waiting_human",
                view=waiting_view,
                approval_id=outcome.suspended.approval_id,
            )
        if outcome.cancelled:
            # 先关阶段再写终态：否则 stage.finished 落在 run.cancelled 之后（B2）。
            self._close_stage(writer, request_id, "executing", ok=False)
            return self._settle_cancelled(request_id, writer)
        if outcome.failed:
            self._close_stage(writer, request_id, "executing", ok=False)
            reason = outcome.reason or "execution_failed"
            self._summarize_partial_failure(request_id, writer, plan, reason)
            return self._fail(request_id, writer, reason)
        if outcome.replan_for is not None:
            # 修订预算用尽，或修订没能产出一份可用计划 → 按失败收口。
            # 不允许"步骤挂了但 run 显示 completed"。
            self._close_stage(writer, request_id, "executing", ok=False)
            info = outcome.replan_for
            reason = (
                outcome.replan_reason
                or f"replan_unavailable: {info.step_id}:{info.failure_class}:{info.error_code or 'assertion'}"
            )
            self._summarize_partial_failure(request_id, writer, plan, reason)
            return self._fail(
                request_id,
                writer,
                reason,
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
        workspace = self._workspace_for_request(request_id)
        cancel = self.deps.cancel_events.get(request_id)
        executor = Executor(
            self.deps.registry,
            self.deps.artifacts,
            writer,
            workspace=workspace,
            budget=self.deps.config.budget,
            cancel=cancel,
            redact_rules=self.deps.config.redact,
            tool_cache=self.deps.tool_cache,
        )
        session_id = str(self.deps.store.read(run_id=request_id)[0].session_id or "")
        session_approved = self.deps.state.session_tool_grants(session_id)
        configured_auto = frozenset(getattr(self.deps.config.budget, "auto_approve_tools", ()) or ())
        execution = Execution(
            executor=executor,
            verifier=Verifier(),
            registry=self.deps.registry,
            writer=writer,
            policy=self.deps.policy,
            auto_approve=configured_auto | (session_approved & SESSION_REUSABLE_APPROVAL_TOOLS),
            cancel=cancel,
            plan_version=plan.version,
            max_wall_s=float(self.deps.config.budget.max_wall_s),
        )
        initial_steps = int(self._view(request_id).budget.get("step", 0))
        return execution.run(request_id, plan, already_passed=already, approved=approved, initial_steps=initial_steps)

    def _emit_replan_rejected(
        self,
        writer: Writer,
        request_id: str,
        *,
        version: int,
        issues: list[dict[str, Any]],
        plan_hash: str,
    ) -> None:
        self._emit(
            writer,
            EventType.PLAN_REJECTED,
            {
                # replan 的"第几次"是计划版本，不是草案 attempt；字段名必须区分。
                "plan_version": version,
                "issues": issues,
                "plan_hash": plan_hash,
            },
            request_id,
        )

    def _validate_replan_result(
        self,
        writer: Writer,
        request_id: str,
        outcome: ExecutionOutcome,
        *,
        version: int,
        max_steps: int,
        result: PlanningResult | None,
        raw_reply: str,
    ) -> tuple[FrozenPlan | None, list[dict[str, Any]]]:
        """校验一次 replan 结果；不通过时落 `plan.rejected` 并返回诊断 issues。"""
        if result is None:
            issues = [
                {
                    "code": "unparseable_reply",
                    "detail": f"replan 输出无法解析为合法 JSON: {clip(raw_reply, 200)}",
                }
            ]
            self._emit_replan_rejected(writer, request_id, version=version, issues=issues, plan_hash="")
            outcome.replan_reason = "replan_rejected:unparseable"
            return None, issues
        if result.kind != "plan" or result.plan is None:
            issues = [{"code": "non_plan_reply", "detail": f"replan 必须输出 kind=plan，收到 kind={result.kind}"}]
            self._emit_replan_rejected(writer, request_id, version=version, issues=issues, plan_hash="")
            outcome.replan_reason = "replan_rejected:non_plan"
            return None, issues
        draft = result.plan
        draft_hash = _draft_hash(draft)
        draft_issues = check_draft(draft, self.deps.catalog, max_steps=max_steps)
        if draft_issues:
            self._emit_replan_rejected(writer, request_id, version=version, issues=draft_issues, plan_hash=draft_hash)
            outcome.replan_reason = "replan_rejected:draft"
            return None, draft_issues
        revised = self._freeze(draft, version=version)
        reference_problems = reference_issues(revised, self._tool_schemas(), self._tool_specs())
        if reference_problems:
            self._emit_replan_rejected(
                writer, request_id, version=version, issues=reference_problems, plan_hash=draft_hash
            )
            outcome.replan_reason = "replan_rejected:reference"
            return None, reference_problems
        return revised, []

    def _completed_observations_for_replan(self, request_id: str, plan: FrozenPlan) -> list[dict[str, str]]:
        """提取已通过步骤的精简观测结果，供重规划承接真实上下文。"""
        results = self._results_from_events(request_id)
        completed: list[dict[str, str]] = []
        total_chars = 0
        for step in plan.steps:
            res = results.get(step.id)
            if res is None or not res.ok:
                continue
            raw = res.observations
            text = json.dumps(raw, ensure_ascii=False, default=str) if isinstance(raw, (dict, list)) else str(raw or "")
            clipped = clip(text, 500)
            if total_chars + len(clipped) > 4000:
                break
            total_chars += len(clipped)
            completed.append({"step_id": step.id, "tool": step.tool, "output": clipped})
        return completed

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
        """有界修订：把失败事实交给 Planning 重写（≤max_plan_attempts 次纠错重试）。"""
        info = outcome.replan_for
        if info is None:
            return None
        visible_catalog, visible_names = self._initial_disclosure(seed_names=tuple(plan.capability_snapshot))
        attempts = max(1, int(getattr(self.deps.config.budget, "max_plan_attempts", 3)))
        max_steps = int(getattr(self.deps.config.budget, "max_steps", 8))
        replan_ctx = {
            "step_id": info.step_id,
            "failure_class": str(info.failure_class),
            "error_code": info.error_code or "",
            "error_message": info.error_message,
            "damage": info.damage,
            "threshold": info.threshold,
            "plan_lines": _draft_lines(plan),
            "completed_steps": self._completed_observations_for_replan(request_id, plan),
        }
        multi_epoch = self._summary_scope(request_id) == "epoch_delta"
        retry_issues: list[dict[str, Any]] = []
        discover_rounds = 0
        attempt = 0
        while attempt < attempts:
            if self._cancel_requested(request_id):
                return None
            began = time.perf_counter()
            captured: list[ModelReply] = []
            result = llm_plan(
                self.deps.model,
                visible_catalog,
                text or "",
                max_steps=max_steps,
                retry_issues=retry_issues,
                replan_context=replan_ctx,
                output_schemas=self.deps.observed_schemas.describe(allowed_tools=_visible_tool_names(visible_catalog)),
                capability_index=self._remaining_index_for(visible_names),
                checkpoint_context=self._request_context(request_id),
                multi_epoch=multi_epoch,
                on_reply=captured.append,
            )
            self._model_called(
                writer, request_id, "executing", began, captured[0] if captured else None, disclosed=visible_names
            )
            if self._cancel_requested(request_id) or not captured:
                return None
            if result is not None and result.kind == "discover":
                if discover_rounds < 2:
                    visible_catalog, visible_names, added = self._expand_visible(
                        visible_names, result.requested_capabilities
                    )
                    if added:
                        discover_rounds += 1
                        continue
                attempt += 1
                retry_issues = [{"code": "discover_exhausted", "detail": "请基于当前已展开能力直接输出 plan。"}]
                continue
            attempt += 1
            revised, issues = self._validate_replan_result(
                writer,
                request_id,
                outcome,
                version=version,
                max_steps=max_steps,
                result=result,
                raw_reply=str(captured[0].text or ""),
            )
            if revised is None:
                retry_issues = issues
                continue
            outcome.replan_reason = ""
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
        return None

    # ===================================================== stage 3 summarize ==
    def _render_summary_to_events(
        self,
        request_id: str,
        writer: Writer,
        plan: FrozenPlan,
        results: dict[str, StepOutcome],
        *,
        failure: str = "",
    ) -> Summary:
        version = self.deps.stage_versions.get("summarizing", "llm")
        scope = self._summary_scope(request_id)
        if version == "template":
            summary = template_summary(plan, results, failure=failure, scope=scope)
        else:
            began = time.perf_counter()
            captured: list[ModelReply] = []
            user_goal = _request_text(self.deps.store.read(run_id=request_id))
            summary = llm_summary(
                self.deps.model,
                plan,
                results,
                user_goal=user_goal,
                user_memory_digest=self._user_memory_digest(request_id, user_goal) if scope == "request" else "",
                failure=failure,
                on_reply=captured.append,
                scope=scope,
            )
            self._model_called(writer, request_id, "summarizing", began, captured[0] if captured else None)

        documents = collect_delivery_documents(plan, self.deps.store.read(run_id=request_id), self.deps.artifacts)
        if documents:
            summary = replace(summary, documents=documents)
        sourced, inferred = summary.counts()
        self._emit(
            writer,
            EventType.SUMMARY_RENDERED,
            {
                "generated_by": summary.generated_by,
                "scope": summary.scope,
                "sourced_count": sourced,
                "inferred_count": inferred,
                "chars": len(summary.conclusion),
                "evidence_seqs": [
                    f"step:{r.ref.split(':', 1)[1]}" for r in summary.reasons if r.kind == "sourced" and r.ref
                ],
                "conclusion": summary.conclusion,
                "reasons": [{"text": r.text, "kind": r.kind, "ref": r.ref} for r in summary.reasons],
                "documents": [document.to_dict() for document in summary.documents],
                "fallback_reason": summary.fallback_reason,
            },
            request_id,
        )
        return summary

    def _summarize_partial_failure(
        self,
        request_id: str,
        writer: Writer,
        plan: FrozenPlan,
        failure_reason: str,
    ) -> None:
        """部分步骤已通过但后续重规划用尽时，补跑一次收口以保留已采集的真实事实。"""
        results = self._results_from_events(request_id)
        if not any(r.ok for r in results.values()):
            return
        self._open_stage(writer, request_id, "summarizing")
        self._render_summary_to_events(request_id, writer, plan, results, failure=failure_reason)
        self._close_stage(writer, request_id, "summarizing", ok=True)

    def _summarize_phase(
        self,
        request_id: str,
        writer: Writer,
        plan: FrozenPlan,
        outcome: ExecutionOutcome,
    ) -> PesOutcome:
        self._open_stage(writer, request_id, "summarizing")
        if self._cancel_requested(request_id):
            self._close_stage(writer, request_id, "summarizing", ok=False)
            return self._settle_cancelled(request_id, writer)
        # 事实源必须是**事件流**，不是本次执行的 outcome：审批挂起会中断执行，
        # 恢复后的 outcome 只含恢复后跑过的步骤，用它收口会丢掉挂起前的步骤事实。
        results = self._results_from_events(request_id)
        summary = self._render_summary_to_events(request_id, writer, plan, results)

        # 会话记忆：收口之后把结论写进去，供下一轮 Planning 参考（B7）。
        # 记忆是派生缓存，不是事实源；事件流仍是唯一真相。
        session_id = self._view(request_id).session_id
        if session_id and self._session_memory_enabled(request_id):
            self.deps.state.session_put(
                session_id,
                {"last_conclusion": summary.conclusion[:400], "last_request": request_id},
            )
            self._compact_conversation(request_id, writer, session_id)
            if summary.scope == "request":
                self._maybe_extract_user_memory_async(request_id, summary.conclusion)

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
        self.deps.cancel_events.pop(request_id, None)
        return PesOutcome(
            request_id=request_id,
            status="completed",
            view=self._view(request_id),
            needs_more_epochs=bool(plan.draft.needs_more_epochs),
        )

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
        suspended = _suspended_seconds(self.deps.store.read(run_id=request_id), since=started)
        duration_ms = max(0, int((time.time() - started - suspended) * 1000))
        self._emit(
            writer,
            EventType.STAGE_FINISHED,
            {
                "stage": stage,
                "stage_version": self.deps.stage_versions.get(stage, "llm"),
                "duration_ms": duration_ms,
                "ok": ok,
            },
            request_id,
        )

    def _model_called(
        self,
        writer: Writer,
        request_id: str,
        stage: str,
        began: float,
        reply: ModelReply | None = None,
        *,
        purpose: str = "",
        disclosed: Sequence[str] | None = None,
    ) -> None:
        """落一次模型调用的事实；token 直接取适配器解析出的 usage（B8）。"""
        payload: dict[str, Any] = {
            "purpose": purpose or stage,
            "tokens_in": int(getattr(reply, "tokens_in", 0) or 0),
            "tokens_out": int(getattr(reply, "tokens_out", 0) or 0),
            "tokens_cached": int(getattr(reply, "tokens_cached", 0) or 0),
            "duration_ms": int((time.perf_counter() - began) * 1000),
        }
        if disclosed is not None:
            payload["disclosed"] = list(disclosed)
        self._emit(
            writer,
            EventType.MODEL_CALLED,
            payload,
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
        self.deps.cancel_events.pop(request_id, None)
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

    def _learn_observation_schemas(self, plan: FrozenPlan, outcome: ExecutionOutcome) -> None:
        """把成功步骤的真实返回结构学下来，供下一轮 Planning 与引用校验使用（W1）。"""
        by_id = {step.id: step for step in plan.steps}
        for step_id, result in outcome.results.items():
            step = by_id.get(step_id)
            if step is not None and result.outcome.ok:
                self.deps.observed_schemas.record(step.tool, result.outcome.observations)

    def _tool_schemas(self) -> dict[str, dict[str, Any]]:
        """工具名 → 输出结构：**厂商声明优先**，没声明才用学到的（W1）。

        学到的结构来自一次观测，可能不完整；拿它压过厂商声明会把合法计划拒掉。
        """
        return {spec.name: spec.observations_schema for spec in self.deps.registry.specs() if spec.observations_schema}

    def _tool_specs(self) -> dict[str, Any]:
        return {spec.name: spec for spec in self.deps.registry.specs()}

    def _request_user_id(self, request_id: str) -> str:
        for ev in self.deps.store.read(run_id=request_id):
            if ev.type is EventType.CONTEXT_CREATED:
                raw = str(ev.payload.get("user_id") or "").strip()
                if raw:
                    return raw
        return "default"

    def _user_memory_digest(self, request_id: str, query: str) -> str:
        if self.deps.user_memory is None:
            return ""
        return self.deps.user_memory.retrieve_for_prompt(user_id=self._request_user_id(request_id), query=query)

    def _promote_skill_capabilities(
        self,
        catalog: CapabilityCatalog,
        names: tuple[str, ...] | None,
        skill_caps: tuple[str, ...],
    ) -> tuple[CapabilityCatalog, tuple[str, ...] | None]:
        if names is None or not skill_caps:
            return catalog, names
        extra = tuple(
            self.deps.catalog.canonical_name(cap)
            for cap in skill_caps
            if self.deps.catalog.canonical_name(cap) in self.deps.catalog
        )
        merged = tuple(sorted(set(names) | set(extra)))
        if merged == names:
            return catalog, names
        return self.deps.catalog.subset(merged), merged

    def _match_skills(self, request_id: str, query: str) -> tuple[str, tuple[str, ...]]:
        if self.deps.skills is None:
            return "", ()
        sop, caps, matched_ids = self.deps.skills.match_detailed(
            user_id=self._request_user_id(request_id),
            query=query,
        )
        if matched_ids:
            workspace = self._workspace_for_request(request_id)
            workspace.mkdir(parents=True, exist_ok=True)
            self.deps.skills.stage_scripts(matched_ids, workspace)
        return sop, caps

    def _maybe_extract_user_memory_async(self, request_id: str, conclusion: str) -> None:
        store = self.deps.user_memory
        if store is None or not isinstance(self.deps.model, OpenAICompatibleModel):
            return
        if os.environ.get("JAGENT_AUTO_MEMORY", "1").strip().lower() in {"0", "false", "off", "no"}:
            return
        user_id = self._request_user_id(request_id)
        settings = store.get_settings(user_id)
        if not settings.auto_extract:
            return
        events = self.deps.store.read(run_id=request_id)
        user_text = _request_text(events)
        if detect_explicit_memory(user_text) is not None:
            return
        status = "active" if settings.auto_approve else "pending"
        model = self.deps.model

        def _worker() -> None:
            for item in extract_memory_candidates(model, user_text, conclusion):
                try:
                    store.add(
                        item["content"],
                        user_id=user_id,
                        kind=item["kind"],
                        tags=item["tags"],
                        source="auto_extracted",
                        status=status,
                    )
                except ValueError:
                    continue

        threading.Thread(target=_worker, daemon=True).start()

    def _memory_digest(self, request_id: str) -> str:
        events = self.deps.store.read(run_id=request_id)
        if not events:
            return ""
        if not self._session_memory_enabled(request_id, events):
            return ""
        session_id = events[0].session_id
        items = self.deps.state.session_get(session_id)
        lines = [f"- {k}: {v}" for k, v in list(items.items())[:10]]
        budget = self.deps.config.budget
        memory = self.deps.state.conversation_get(session_id)
        turns = project_conversation_turns(self.deps.store.read(session_id=session_id), include_run_id=request_id)
        digest = format_conversation_digest(
            memory,
            turns,
            recent_turns=int(getattr(budget, "conversation_recent_turns", 4)),
            max_chars=int(getattr(budget, "conversation_memory_chars", 12_000)),
        )
        if digest:
            lines.append(digest)
        return "\n".join(lines)

    def _compact_conversation(self, request_id: str, writer: Writer, session_id: str) -> None:
        """会话级滚动摘要压缩；Job Epoch 已在此前被 use_session_memory=False 跳过。"""
        budget = self.deps.config.budget
        turns = project_conversation_turns(self.deps.store.read(session_id=session_id), include_run_id=request_id)
        memory = self.deps.state.conversation_get(session_id)
        chosen = should_compress(
            turns,
            memory,
            recent_turns=int(getattr(budget, "conversation_recent_turns", 4)),
            after_turns=int(getattr(budget, "conversation_compact_after_turns", 12)),
            compact_chars=int(getattr(budget, "conversation_compact_chars", 4_000)),
        )
        if not chosen:
            return
        began = time.perf_counter()
        reply: ModelReply | None = None
        update = None
        try:
            update, reply = compress_conversation(self.deps.model, memory, chosen, through_seq=chosen[-1].end_seq)
        except (ModelUnavailable, ModelCallFailed):
            update = None
        self._model_called(writer, request_id, "summarizing", began, reply, purpose="conversation_compact")
        if update is not None:
            self.deps.state.conversation_put(
                session_id,
                summary=update.summary,
                facts=update.facts,
                through_seq=update.through_seq,
            )

    def _session_memory_enabled(self, request_id: str, events: list[Any] | None = None) -> bool:
        run_events = events if events is not None else self.deps.store.read(run_id=request_id)
        for event in run_events:
            if event.type is EventType.CONTEXT_CREATED and event.payload.get("use_session_memory") is False:
                return False
        return True

    def _env(self) -> dict[str, Any]:
        """run.started.env：本次运行的装配指纹（内容自由，用于回放对账）。"""
        cfg = self.deps.config
        return {
            "policy": "pes-v2",
            "stages": dict(self.deps.stage_versions),
            "max_steps": int(getattr(getattr(cfg, "budget", None), "max_steps", 8)),
            # 按模型统计误拒率 / AB 对比需要模型身份；未配置模型时如实写 unknown。
            "model": self.deps.model_name or "unknown",
            "reference_policy": REFERENCE_POLICY,
        }

    def _workspace_dir(self, workspace_rel: str, request_id: str) -> Path:
        """解析工作区：空 = 旧路径；Job 共享路径必须在当前数据根内（无穿越）。"""
        root = self.deps.root.resolve()
        if not workspace_rel:
            if not request_id or "/" in request_id or "\\" in request_id or ".." in request_id or ":" in request_id:
                raise ValueError(f"invalid request_id: {request_id!r}")
            ws_root = (root / "ws").resolve()
            candidate = (ws_root / request_id).resolve()
            if candidate == ws_root or not candidate.is_relative_to(ws_root):
                raise ValueError(f"request_id escapes workspace root: {request_id!r}")
            return candidate
        candidate = (root / workspace_rel).resolve()
        if candidate == root or not candidate.is_relative_to(root):
            raise ValueError(f"workspace_rel escapes data root: {workspace_rel!r}")
        return candidate

    def _workspace_for_request(self, request_id: str) -> Path:
        for event in self.deps.store.read(run_id=request_id):
            if event.type is EventType.CONTEXT_CREATED:
                rel = str(event.payload.get("workspace_rel") or "")
                if rel:
                    return self._workspace_dir(rel, request_id)
        return self._workspace_dir("", request_id)

    def _request_context(self, request_id: str) -> str:
        for event in self.deps.store.read(run_id=request_id):
            if event.type is EventType.CONTEXT_CREATED:
                return str(event.payload.get("continuation_context") or "")
        return ""

    def _summary_scope(self, request_id: str) -> str:
        for event in self.deps.store.read(run_id=request_id):
            if event.type is EventType.CONTEXT_CREATED:
                return str(event.payload.get("summary_scope") or "request")
        return "request"

    def _downstream(self, plan: FrozenPlan, step_id: str) -> set[str]:
        graph = {s.id: set(s.depends_on) for s in plan.steps}
        return downstream_steps(graph, step_id)


# --------------------------------------------------------------------------- #
# 小工具
# --------------------------------------------------------------------------- #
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


def _unparseable_retry_issues(captured: Sequence[ModelReply]) -> list[dict[str, Any]]:
    if not captured:
        return []
    excerpt = clip(str(captured[0].text or ""), 200)
    return [
        {
            "code": "unparseable_reply",
            "detail": f"上一轮输出无法解析为合法 JSON（可能被截断），请精简并输出完整 JSON: {excerpt}",
        }
    ]


def _visible_tool_names(catalog: CapabilityCatalog) -> frozenset[str]:
    """提取可见能力对应的底层工具名，用于过滤历史观测 Schema。"""
    names: set[str] = set()
    for cap in catalog.all():
        names.update(cap.tools)
        if cap.entrypoint:
            names.add(cap.entrypoint)
    return frozenset(names)


def _draft_lines(plan: FrozenPlan) -> tuple[str, ...]:
    """旧计划的逐行摘要（`args` 用 repr）；可能很长，由 planning 负责压行。"""
    return tuple(f"{s.id}:{s.tool}({s.args})" for s in plan.steps)


def _approval_payload_changed(events: list[Any], approval: dict[str, Any]) -> bool:
    """审批时记下的载荷摘要是否仍等于当前计划的这一步（H4/B12）。

    挂起期间计划理论上不变；一旦变了（事件被改写、或恢复到了另一版计划），
    批准就不再代表"人看过的那份参数"，必须拒绝而不是照跑。
    """
    expected = str(approval.get("payload_hash") or "")
    step_id = str(approval.get("step_id") or "")
    plan = _current_plan(events)
    if not expected or plan is None or not step_id:
        return False
    for step in plan.steps:
        if step.id == step_id:
            return digest_of(dict(step.args or {})) != expected
    return False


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


def _request_text(events: Sequence[Any]) -> str:
    """从 `context.created` 取回请求原始目标（跨挂起不丢）。"""
    for event in events:
        if event.type is EventType.CONTEXT_CREATED:
            return str(event.payload.get("text") or "")
    return ""


def _suspended_seconds(events: Sequence[Any], *, since: float) -> float:
    """统计某阶段开始后（`event.at >= since`）所有挂起→恢复区间的累计秒数。"""
    total = 0.0
    suspended_at: float | None = None
    for event in events:
        at = float(getattr(event, "at", 0.0) or 0.0)
        if at < since:
            continue
        if event.type is EventType.RUN_SUSPENDED:
            if suspended_at is None:
                suspended_at = at
        elif event.type is EventType.RUN_RESUMED and suspended_at is not None:
            total += max(0.0, at - suspended_at)
            suspended_at = None
    return total
