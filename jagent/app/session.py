"""JAgent v8 · Session 与 turn 驱动。

Session 编排一个 turn 的完整生命周期：路由、规划草稿、E19 证据合成、调用 gate/grounding
判定、终态投递、人工挂起/恢复、L2 记忆起草、取消。判定由注入的 gate/grounding 完成，
事件只经 Writer 落盘（不做最终对错判定是设计约束，但确实会调用 gate 并 emit 事件）。

关于为何不再往下拆（整理/清理时确认）：本文件剩余职责簇（E19 合成、gate 记录、规划草稿、
人工恢复/取消）是**共享状态直调型**——它们靠可变的 `_pending_turns`（被 resume/_execute/
cancel 三处读写，且测试直接访问）和彼此直接方法调用连接，而非通过状态转移事件。强拆会
引入状态代理和大量回指，比现状更乱。已抽出的独立职责：TurnOutcome（outcome.py）、L2 记忆
（session_memory.py）。要再拆需先把共享状态收敛为显式 context 对象——另案，不在本次范围。

一个 turn 的流向严格按图：

    Router ─┬─ 模糊 → Clarify ─► Propose ─► 合规校验 ─┬─ 通过 ─► 输出建议
            │                              ▲          │
            │                              └── 打回重问 ┘
            └─ 确定 → Clarify ─► Planner ─► Executor …

「澄清后露出确定性意图」由下一次 Router 判定实现（每 turn 重路由），不是内部 while。
每个 turn 都有出口（answered / needs_input / handed_off），不存在挂在半路的 turn。
"""

from __future__ import annotations

import json
import time
import uuid
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Sequence, cast

from .. import logsupport
from ..agent.delivery import DEFAULT_DISCLAIMER, fallback, render
from ..agent.planner import PlanningError
from ..agent.propose import ProposeError
from ..agent.router import AskRouter
from ..contracts import (
    Advice,
    AdviceDraft,
    Budget,
    Citation,
    Claim,
    ClarifyDraft,
    Delivery,
    EventType,
    EvidenceBundle,
    EvidenceItem,
    IntentDecision,
    IntentType,
    MemoryDraft,
    Question,
    Regime,
    ReplyDraft,
    RunStateError,
    RunStatus,
    Slot,
    StepStatus,
    digest_of,
    plan_to_dict,
)
from ..evidence import missing
from ..gate.rules import SOFT_VIOLATION_CODES, reviewable_text, scan_reply
from ..grounding import CHECK_CITATIONS, CHECK_DIRECTIVES, number_claims
from ..harness.fold import RunState, SessionState, World
from ..harness.human import HumanCenter
from ..harness.ownership import owner_session_id
from ..harness.plancheck import PlanIssue, first_message
from ..harness.writer import Writer
from ..ports import AdviceGatePort
from ..slot_render import SlotReport, render_slots
from .outcome import TurnOutcome
from .report_delivery import build_run_delivery, delivery_dict
from .runner import Runner
from .session_memory import MemoryManager

PATH_SLOT = "__path__"

_NO_MODEL_PLAN_TEXT = (
    "这台服务现在没接模型，我拆不了可执行的计划。配置 LLM_BASE_URL / LLM_API_KEY / LLM_MODEL_NAME 之后我再试。"
)

_NO_MODEL_ADVICE_TEXT = (
    "判断类的建议需要接模型才能给，这台服务现在没接模型。配置 LLM_BASE_URL / LLM_API_KEY / LLM_MODEL_NAME 之后我再试。"
)

#: 模型层故障（配额耗尽 / 网络 / 鉴权）：不是计划质量问题，要说清是环境问题。
_MODEL_OUTAGE_TEXT = "模型暂时不可用（配额、网络或鉴权），这次没能开始。稍后再试。"
#: U2 收尾（D-028）：取消的 run 没有结论可给，会话流以这条 reply 通知收尾。
_CANCEL_NOTICE = "任务已取消，未产出结论。"


@dataclass(frozen=True)
class SessionDeps:
    """Session 的依赖集合（整洁度 Finding 5）。

    原来是 ``Session.__init__`` 的 15 个关键字参数；这里只把它们分组，
    字段赋值与对象图不变。装配处组装一次，Session 本身不再记参数顺序。
    """

    writer: Writer
    router: Any
    gate: AdviceGatePort
    planner: Any
    runner: Runner
    human: HumanCenter
    budget: Budget
    propose: Any | None = None
    artifacts: Any | None = None
    registry: Any | None = None
    summarizer: Any | None = None


@dataclass(frozen=True)
class SessionIdentity:
    """Session 的身份与路径（与依赖分开，便于复用同一组 deps 起多个对话）。"""

    workspace: Path
    session_id: str | None = None
    root: Path | None = None


class Session:
    def __init__(self, *, deps: SessionDeps, identity: SessionIdentity, fallback_router: Any = None) -> None:
        self.writer = deps.writer
        self.router = deps.router
        self.gate = deps.gate
        self.planner = deps.planner
        self.propose = deps.propose
        self.runner = deps.runner
        self.human = deps.human
        self.budget = deps.budget
        self.workspace = identity.workspace
        self.registry = deps.registry
        self.artifacts = deps.artifacts
        #: run 收尾复述（D-042 / I8）：终态之后才调用，模型不进终态事务。
        self.summarizer = deps.summarizer
        #: 应用数据根（D-030 L2）：memory.md 写在 `<root>/memory/`，不是任务
        #: workspace（那会被清空/替换）；None = 记忆落盘不可用（只起草不持久）。
        self.root = Path(identity.root) if identity.root is not None else None
        self.session_id = identity.session_id or ("s_" + uuid.uuid4().hex[:8])
        #: L2 长期记忆职责簇（D-030）：起草/确认/取消/注入，独立于 turn 编排。
        self._memory = MemoryManager(self.writer, self.root)
        self._pending: Question | None = None
        #: 因人工确认挂起的 turn 上下文（run_id -> decision/text）：恢复后还要合成建议。
        self._pending_turns: dict[str, tuple[IntentDecision, str]] = {}
        #: 模型路由挂了（confidence=0 的 fallback）就退回确定性兜底：不猜意图，
        #: 直接问用户「要建议还是要执行」。降级要在事件的 reason 里留痕。
        self.fallback_router = fallback_router or AskRouter()
        #: planner 问过的动态槽位名。用户的回答只允许写进这些槽
        #: （RT-H2 的防污染性质：白名单由 planner 现场声明，不由静态词表守）。
        self._dynamic_slots: set[str] = set()

    @property
    def pending_question(self) -> Question | None:
        """当前挂起的澄清问题（只读投影；消费者不再 getattr 私有属性）。"""

        return self._pending

    @property
    def _draft_capable(self) -> bool:
        """planner 是否支持 clarify/reply/advice 三种草稿模式（即 LLMPlanner）。"""
        return bool(getattr(self.planner, "draft_capable", False))

    @property
    def world(self) -> World:
        return self.writer.world

    @property
    def state(self) -> SessionState:
        return self.world.session(self.session_id)

    # ------------------------------------------------------------------ turn --
    def handle_turn(self, text: str, answers: dict[str, str] | None = None) -> TurnOutcome:
        answers = dict(answers or {})
        # TTL 过期的挂起 run 先收走（BUG2-08 余项）：确定性扫描，无后台线程。
        self._reap_expired_approvals()
        # 输入上限：事件日志是持久化的，不能让一次请求把它撑大（红队 RT-H1）。
        text = text[:2000]
        self.writer.emit(EventType.TURN_RECEIVED, {"text_hash": digest_of(text), "text": text})

        # D-030 L2：有待确认的记忆条目时，先看用户是不是在确认/取消——
        # 这两个词不当普通输入路由（M6-A：起草-确认流）。
        pending = self.state.pending_memory
        if pending:
            if self._memory.is_confirm(text):
                return self._memory.confirm(pending, max(len(self.state.turns), 1))
            if self._memory.is_cancel(text):
                return self._memory.cancel()

        path_answer = answers.pop(PATH_SLOT, None)
        # 被拦后的回答不是槽位；先摘掉它，免得当未知槽位污染账本（审计 G-03）。
        answers.pop("__violation__", None)
        # 未知槽位名一律忽略，否则可以跨 turn 污染槽位账本（红队 RT-H2）。
        # 白名单 = planner 本会话澄清时问过的动态槽位（域知识不写死在词表里）
        # ∪ 事件日志里持久化的历史白名单（BUG2-04：重启后内存是空的）。
        allowed = self._dynamic_slots | self.state.dynamic_slots
        for name, value in answers.items():
            if name not in allowed:
                continue
            self.writer.emit(EventType.SLOT_UPDATED, {"name": name, "value": value, "source": "user"})

        # Router：每个 turn 都跑（长对话里意图会漂移）
        if path_answer is not None:
            intent = IntentType.ADVISE if "建议" in path_answer else IntentType.EXECUTE
            decision = IntentDecision(
                type=intent,
                confidence=0.9,
                missing_params=(),
                reason="path_choice",
            )
            self.writer.emit(EventType.INTENT_CONFIRMED, {"type": intent.value, "via": "path_choice"})
        else:
            decision = self.router.route(
                text=text,
                slots=self.state.slots,
                turns=self._history_lines(),
                memory=self._memory.lines(),
            )
            # 模型路由失败（返回 confidence=0 的 fallback）时退回规则路由：
            # 把"跑测试"判成建议，比承认模型挂了更糟。
            if decision.confidence <= 0.0 and "fallback" in (decision.reason or ""):
                rule_decision = self.fallback_router.route(
                    text=text,
                    slots=self.state.slots,
                    turns=self._history_lines(),
                    memory=self._memory.lines(),
                )
                decision = replace(rule_decision, reason=f"router_degraded_to_rules:{decision.reason}")

        self.writer.emit(
            EventType.INTENT_ROUTED,
            {
                "type": decision.type.value,
                "confidence": decision.confidence,
                "missing_params": list(decision.missing_params),
                "single_step": decision.single_step,
                "phase": "initial",
                "reason": decision.reason,
            },
        )
        logsupport.event(
            "route",
            session=self.session_id,
            intent=decision.type.value,
            single_step=decision.single_step,
            conf=decision.confidence,
            reason=decision.reason,
            missing=list(decision.missing_params),
        )

        # 置信度不够：先问「要建议还是要执行」，不猜。
        # 这道闸只服务降级装配（UnavailablePlanner）：draft_capable 的 planner
        # 自己用 mode 决定路径（steps/clarify/advice/reply 本来就是路径），
        # 再问一遍只会白白多一轮。
        if path_answer is None and decision.needs_path_choice and not self._draft_capable:
            question = self._ask_path_choice()
            return self._needs_input(question, decision)

        if decision.type is IntentType.ADVISE and not self._draft_capable:
            # 降级装配没有建议能力（模板建议层已删）：诚实说明，而不是给模板话术。
            self.writer.emit(EventType.TURN_ENDED, {"outcome": "answered"})
            return TurnOutcome(
                status="answered",
                text=_NO_MODEL_ADVICE_TEXT,
                decision=decision,
            )
        return self._execute(decision, text)

    # -------------------------------------------------------------- 执行路径 --
    def _execute(self, decision: IntentDecision, text: str) -> TurnOutcome:
        tools = self.registry.descriptors() if self.registry is not None else []
        if not self._draft_capable:
            try:
                draft = self.planner.plan(
                    decision=decision,
                    slots=self.state.slots,
                    tools=tools,
                    text=text,
                    turns=self._history_lines(),
                    memory=self._memory.lines(),
                )
            except Exception as exc:  # 规划失败要给用户一句人话，不能抛 500
                return self._planning_failure(exc, decision, attempt=1)
            attempt = 1
        else:
            draft, attempt, failure = self._plan_with_feedback(decision, text, tools)
            if failure is not None:
                return failure
            assert draft is not None  # noqa: S101 - 内部不变量：两条规划分支都返回 draft 或 failure

        # planner 的草稿模式：澄清 / 直接回答 / 建议 / 长期记忆起草。计划本身走下面的原流程。
        if isinstance(draft, ClarifyDraft):
            return self._clarify_draft(draft, decision)
        if isinstance(draft, ReplyDraft):
            return self._reply_draft(draft, decision)
        if isinstance(draft, AdviceDraft):
            return self._advice_draft(draft, decision)
        if isinstance(draft, MemoryDraft):
            return self._memory.draft(draft, decision, text)

        plan = draft
        self.writer.emit(
            EventType.PLAN_PROPOSED,
            {"plan": plan_to_dict(plan), "plan_hash": plan.hash(), "attempt": attempt},
        )

        # E19：空计划没有取数路径，直接 Propose（不建 run；mode 由 gate 判 framework）。
        trigger = self._e19_trigger(decision, plan)
        if trigger is not None and not plan.steps:
            synthesized = self._compose_advice(decision, text, plan, run_id=None, trigger=trigger)
            if synthesized is not None:
                return synthesized
            self.writer.emit(EventType.TURN_ENDED, {"outcome": "answered"})
            return TurnOutcome(status="answered", text=_NO_MODEL_ADVICE_TEXT, decision=decision)

        outcome = self.runner.start_and_run(plan)
        if outcome.status == RunStatus.WAITING_HUMAN:
            # 挂起不合成；resume 之后再用同一份请求上下文收尾（E19 / D-002）。
            self._pending_turns[outcome.run_id] = (decision, text)
            self.writer.emit(EventType.TURN_ENDED, {"outcome": "handed_off"})
            return TurnOutcome(status=RunStatus.WAITING_HUMAN, run_id=outcome.run_id, decision=decision)
        if outcome.status == RunStatus.CANCELLED:
            # 边界取消消费完毕（D-028）：turn 以 reply 通知收尾（U2）——
            # 不合成、不兜底，Propose 不得因取消被调用。
            self._emit_cancel_notice()
            self.writer.emit(EventType.TURN_ENDED, {"outcome": "answered"})
            return TurnOutcome(
                status="answered",
                run_id=outcome.run_id,
                text=_CANCEL_NOTICE,
                decision=decision,
            )

        # 终态收尾（E19 合成 / R2 复述投递 / 模板兜底）与恢复路径共用同一实现。
        return self._finalize_terminal(decision, text, outcome, plan=plan, run_id=outcome.run_id)

    def _handed_off(self, decision: IntentDecision | None, outcome: Any) -> TurnOutcome:
        """普通收尾：只回 run 的结果摘要（模板文本，verified），不调模型。

        E19 合成失败时用它收尾，避免 gather 回落到 ``Planner.plan``（D-004）。
        """

        result = getattr(outcome, "result", None)
        text = result.summary if result is not None else ""
        self.writer.emit(EventType.TURN_ENDED, {"outcome": "handed_off"})
        return TurnOutcome(
            status="answered",
            text=text,
            run_id=outcome.run_id,
            result=result,
            decision=decision,
            delivery=Delivery(text=text, regime=Regime.VERIFIED) if text else None,
        )

    def _report_delivery(self, decision: IntentDecision | None, outcome: Any) -> TurnOutcome:
        """run 终态之后的人话投递（R2）：草稿 + 接地检查 + regime，落一条事件。

        模型在这里才被调用（I8：不进终态事务）。草稿不合格时投递模板摘要（verified），
        ``fallback{bool,reason}`` 说明原因；两种情况都不会改写 run 的判定（Result 只读）。
        """

        run = self.world.runs.get(outcome.run_id or "")
        # 制品映射（D-058 格子·交付本体）：步 → [(sha256, 全文)]——模型给句柄
        # （步+序号），代码从档案柜逐字取并附哈希引用。
        step_artifacts: dict[str, list[tuple[str, str]]] = {}
        sha_by_id: dict[str, str] = {}
        for event in self.writer.store.read(run_id=outcome.run_id or ""):
            if event.type is EventType.ARTIFACT_WRITTEN:
                sha_by_id[str(event.payload.get("artifact_id"))] = str(event.payload.get("sha256") or "")
        for event in self.writer.store.read(run_id=outcome.run_id or ""):
            if event.type is not EventType.STEP_FINISHED:
                continue
            step_id = str(event.payload.get("step_id") or "")
            entries = step_artifacts.setdefault(step_id, [])
            for artifact_id in event.payload.get("artifact_refs") or []:
                artifact_id = str(artifact_id)
                text = ""
                if self.artifacts is not None:
                    try:
                        text = self.artifacts.get_text(artifact_id) or ""
                    except Exception:  # noqa: BLE001 - 取不到内容的制品只渲染引用行
                        text = ""
                entry = (sha_by_id.get(artifact_id, ""), text)
                if entry not in entries:
                    entries.append(entry)
        delivery = build_run_delivery(
            cast(RunState, run),
            outcome.result,
            summarizer=self.summarizer,
            budget=self.budget,
            artifacts=step_artifacts,
        )
        artifact_id = self._store_delivery_text(delivery.text)
        delivery = replace(delivery, artifact_id=artifact_id)
        self.writer.emit(
            EventType.ADVICE_DELIVERED,
            {
                "advice": {"body": delivery.text},
                "mode": "report",
                "delivery": delivery_dict(delivery),
                "artifact_id": artifact_id,
            },
        )
        self.writer.emit(EventType.TURN_ENDED, {"outcome": "answered"})
        return TurnOutcome(
            status="answered",
            text=delivery.text,
            run_id=outcome.run_id,
            result=outcome.result,
            decision=decision,
            delivery=delivery,
        )

    def _finalize_terminal(
        self, decision: IntentDecision | None, text: str, outcome: Any, *, plan: Any, run_id: str | None
    ) -> TurnOutcome:
        """终态收尾的唯一实现：E19 合成 → R2 复述投递 → 模板兜底。

        ``_execute``（首次执行到终态）与 ``resume_run``（审批恢复到终态）共用。
        2026-11-21 用户报告的"审批后没有总结"就是两份收尾尾巴漂移的产物
        （D-044 只接了首次执行路径）；收敛为一处后，漂移类缺陷失去载体。

        分支语义（与原 ``_execute`` 尾巴逐字对齐）：

        - **E19**（D-002 / D-022）：触发以意图为准（GATHER）或显式 ``then="advice"``，
          且 run 终态 + 所有步 settled -> 证据回 Propose。合成失败（Propose 不可用 /
          输出不合法）**不得**回落到 ``Planner.plan`` 的总结路径（D-004：gather 的
          收尾只能走 Propose），按模板收尾。
        - **R2 收尾投递**（输出分级 D-042 / I8）：终态事件已经落完，模型在这里才参与；
          复述过接地检查带 regime 投递，不合格降级为模板文本（仍 verified）。
          ``result.summary`` 是模板事实，不抢气泡——气泡正文唯一来源是 delivery 文本。
        """

        if plan is not None and self._e19_eligible(outcome):
            trigger = self._e19_trigger(decision, plan)
            if trigger is not None:
                composed = self._compose_advice(decision, text, plan, run_id=run_id, trigger=trigger)
                if composed is not None:
                    # 合成只替"文本"，不替事实：run 的判定/ID 必须留在 TurnOutcome 上，
                    # 否则真实模型下 API 的 body["result"] 会消失（在线链路回归）。
                    return replace(composed, run_id=run_id, result=outcome.result)
                return self._handed_off(decision, outcome)

        if outcome.result is not None and outcome.status in (RunStatus.COMPLETED, RunStatus.FAILED):
            return self._report_delivery(decision, outcome)

        return self._handed_off(decision, outcome)

    # -------------------------------------------------- planner 草稿三种模式 --
    def _plan_with_feedback(
        self, decision: IntentDecision, text: str, tools: list[dict[str, Any]]
    ) -> tuple[Any | None, int, TurnOutcome | None]:
        """草稿循环在 Session：每拒一稿落 plan.rejected，并把 issues 喂回 Planner。"""
        issues: list[PlanIssue] = []
        attempts = max(1, int(self.budget.max_plan_attempts))
        for attempt in range(1, attempts + 1):
            try:
                draft = self.planner.plan(
                    decision=decision,
                    slots=self.state.slots,
                    tools=tools,
                    text=text,
                    feedback=issues,
                    attempt=attempt,
                    turns=self._history_lines(),
                    memory=self._memory.lines(),
                )
                return draft, attempt, None
            except Exception as exc:
                if _is_outage(exc):
                    # 模型层不可用不是草稿质量问题（D-012）：不重试、不落 plan.rejected、
                    # 不计 plan_rejects；turn 的出口用独立 outcome 说清楚。
                    self.writer.emit(EventType.TURN_ENDED, {"outcome": "model_unavailable"})
                    return (
                        None,
                        attempt,
                        TurnOutcome(
                            status="answered",
                            text=_MODEL_OUTAGE_TEXT,
                            decision=decision,
                            error_code="model_unavailable",
                        ),
                    )
                if not _is_planning_failure(exc):
                    raise
                issues = self._issues_of(exc)
                self._emit_plan_rejected(exc, issues, attempt)
                if attempt >= attempts:
                    self.writer.emit(EventType.TURN_ENDED, {"outcome": "plan_rejected"})
                    return (
                        None,
                        attempt,
                        TurnOutcome(
                            status="answered",
                            text=self._plan_rejected_text(issues, attempts),
                            decision=decision,
                            error_code="plan_rejected",
                        ),
                    )
        raise AssertionError("unreachable: plan loop must return or raise")

    def _planning_failure(self, exc: Exception, decision: IntentDecision, attempt: int) -> TurnOutcome:
        """非 draft-capable 装配（没接模型）的失败路径：不重试，诚实说明边界。"""
        if _is_outage(exc):
            self.writer.emit(EventType.TURN_ENDED, {"outcome": "model_unavailable"})
            return TurnOutcome(
                status="answered",
                text=_MODEL_OUTAGE_TEXT,
                decision=decision,
                error_code="model_unavailable",
            )
        if not _is_planning_failure(exc):
            raise exc
        self._emit_plan_rejected(exc, [PlanIssue("PLANNER_FAILED", "", str(exc)[:300])], attempt)
        self.writer.emit(EventType.TURN_ENDED, {"outcome": "answered"})
        return TurnOutcome(status="answered", text=_NO_MODEL_PLAN_TEXT, decision=decision)

    def _issues_of(self, exc: Exception) -> list[PlanIssue]:
        issues = list(getattr(exc, "issues", ()) or ())
        return issues or [PlanIssue("PLANNER_FAILED", "", str(exc)[:300])]

    def _emit_plan_rejected(self, exc: Exception, issues: list[PlanIssue], attempt: int) -> None:
        raw = str(getattr(exc, "raw", "") or "")
        artifact_id = ""
        if raw and self.artifacts is not None:
            artifact_id = self.artifacts.put_text(raw).artifact_id
        plan = getattr(exc, "plan", None)
        self.writer.emit(
            EventType.PLAN_REJECTED,
            {
                "attempt": attempt,
                "plan_hash": plan.hash() if plan is not None else "",
                "issues": [issue.as_dict() for issue in issues],
                "summary": first_message(issues) if issues else type(exc).__name__,
                "draft_artifact_id": artifact_id,
            },
        )
        logsupport.event(
            "plan rejected",
            session=self.session_id,
            attempt=attempt,
            summary=first_message(issues) if issues else type(exc).__name__,
        )

    def _plan_rejected_text(self, issues: list[PlanIssue], attempts: int) -> str:
        head = first_message(issues) if issues else "草稿不合格"
        return (
            f"这个计划我试了 {attempts} 次都没过自己的检查（{head}）。"
            "下一步：把目标拆成更小、每步都有可验证完成态的动作；或者告诉我第一步先做什么。"
        )

    # ------------------------------------------------------- E19 证据合成 --
    def _e19_trigger(self, decision: IntentDecision | None, plan: Any) -> str | None:
        """E19 的唯一触发判据（D-022）：路由意图为 ``GATHER``，或显式 ``then="advice"``。

        ``then`` 只是补充声明，不是"要不要过建议闸门"的开关：gather 意图必须收尾，
        模型少写一个字段不能把它静默降级成执行交付。返回写进 ``gate.checked.trigger``
        的取值（``"intent"`` / ``"then"``），不触发时为 ``None``。
        恢复路径可能拿不到本轮 decision（进程重启后上下文丢失）：此时只剩 ``then``
        可用，与既有"上下文丢了就从事件日志取原文"的降级保持一致。
        """

        if decision is not None and decision.type is IntentType.GATHER:
            return "intent"
        if getattr(plan, "then", None) == "advice":
            return "then"
        return None

    def _e19_eligible(self, outcome: Any) -> bool:
        """E19 触发条件（D-002）：run 终态且所有步 settled，非挂起/取消/恢复中。

        E19 只对 completed / failed 的 run 合成；cancelled（D-028 已实现终态）、
        挂起或恢复中的 run 都不合成。
        """
        run = self.world.runs.get(getattr(outcome, "run_id", ""))
        if run is None:
            return False
        if run.status not in (RunStatus.COMPLETED, RunStatus.FAILED):
            return False
        if run.approval:
            return False
        # 只有 passed / failed 算 settled：failed run 的下游 pending 步意味着
        # 计划并没有走完，此时合成会把"没执行的步"当成"没证据"（C4-01）。
        return all(state.status in (StepStatus.PASSED, StepStatus.FAILED) for state in run.steps.values())

    def _compose_advice(
        self,
        decision: IntentDecision | None,
        text: str,
        plan: Any,
        *,
        run_id: str | None,
        trigger: str,
    ) -> TurnOutcome | None:
        """E19 收尾：``Propose.compose`` -> 回填 seq -> gate -> 投递/兜底。

        - ``missing`` 只从 ``jagent.evidence.missing`` 取（不在 Session 重算）；
        - ``mode`` / ``partial`` 只复制 gate 的结论（不在 Session 重算）；
        - ``trigger`` 是 ``intent`` / ``then``，原样写进 ``gate.checked``（D-022）；
        - 合成失败（模型不可用 / 输出不合法）返回 ``None``，由调用方走普通收尾。
        """
        if self.propose is None:
            return None
        evidence = self._evidence_bundle(run_id, plan) if run_id else EvidenceBundle(run_id="", items=())
        unmet = missing(plan, evidence)
        try:
            active_slots = self._active_slots()
            logsupport.event(
                "slots active",
                session=self.session_id,
                active=len(active_slots),
                stale=len(self.state.slots) - len(active_slots),
            )
            advice = self.propose.compose(
                slots=active_slots,
                text=text or "",
                evidence=evidence,
                missing=unmet,
                then=plan.then,
            )
        except Exception as exc:  # noqa: BLE001 - 合成失败不推翻已完成的 run
            if _is_outage(exc) or isinstance(exc, ProposeError):
                return None
            raise

        # 手写数字声明（预渲染原文，D-057）：只登记不判定——散文数字不可穷举，
        # 数字诚实由槽位渲染构造性保证（引用即槽位，槽位由代码填数）。
        prose_claims = number_claims(reviewable_text(advice))
        advice, slot_report = _render_advice_slots(advice, evidence)
        advice = self.backfill_citation_seqs(advice, run_id)
        verdict = self.gate.check(advice, evidence, plan)
        self._log_gate(verdict, run_id=run_id)
        self.writer.emit(
            EventType.GATE_CHECKED,
            self._gate_payload(
                verdict,
                advice_hash=digest_of(_advice_dict(advice)),
                trigger=trigger,
            ),
        )

        hard = [v for v in verdict.violations if v.code not in SOFT_VIOLATION_CODES]
        soft = [v for v in verdict.violations if v.code in SOFT_VIOLATION_CODES]
        delivered = fallback(hard) if hard else advice
        if verdict.partial:
            # #16：这一行由系统生成（不交给模型），写在投递前的系统声明段里。
            delivered = _append_system_line(delivered, f"{self._failed_step_count(run_id, evidence)} 步未成功")
        unverified_reason = _unverified_reason(prose_claims, soft, slot_report.unresolved)
        outcome = (
            "fallback_framework" if hard else ("delivered_unverified" if unverified_reason else "delivered_grounded")
        )
        logsupport.event(
            "advice outcome",
            session=self.session_id,
            run=run_id,
            outcome=outcome,
            violations=len(verdict.violations),
        )
        if unverified_reason:
            # 诚实软失败（D-055/D-057）：准确性问题只贴标签，不没收内容。
            delivered = _append_system_line(delivered, _unverified_note(prose_claims, soft, slot_report.unresolved))

        self.writer.emit(
            EventType.ADVICE_DELIVERED,
            {
                "advice": _advice_dict(delivered),
                "mode": verdict.mode,
                "partial": verdict.partial,
                "fallback": _fallback_dict(verdict.fallback),
                "artifact_id": self._store_delivery_text(render(delivered)),
                "delivery": delivery_dict(
                    _advice_delivery(
                        render(delivered),
                        verdict,
                        unverified_reason=unverified_reason,
                        claims=(
                            tuple(
                                Claim(kind="prose_number", ref="prose", value=claim_text)
                                for claim_text in prose_claims
                            )
                            + tuple(
                                Claim(
                                    kind="citation",
                                    ref=f"{c.step_id}.{c.field}",
                                    value="",
                                    seq=c.seq,
                                )
                                for c in getattr(verdict, "citations", ())
                                if getattr(c, "seq", None) is not None
                            )
                        ),
                    )
                ),
                "evidence": {
                    "run_id": evidence.run_id,
                    "citations": [_citation_dict(c) for c in verdict.citations],
                },
            },
        )
        self.writer.emit(EventType.TURN_ENDED, {"outcome": "answered"})
        return TurnOutcome(
            status="answered",
            text=render(delivered),
            run_id=run_id,
            decision=decision,
        )

    def _active_slots(self) -> dict[str, Slot]:
        """本轮对话链活跃的槽位（D-058）：最近一次 TURN_ENDED 之后的 slot.updated。

        污染现场（run_25b02e85158b，2026-11-21）：上一个话题（贵州茅台 600519）
        的槽位残留在会话状态里，被模型抄进兖矿能源的建议正文（gate 事后拦下，
        D-057 的软标注兜住了投递，但源头在槽位生命周期）。修复：建议合成只看
        **本轮链活跃**的槽位——链边界 = 最近一条 TURN_ENDED（任意 outcome；
        needs_input 不落 TURN_ENDED，clarify 链内的槽位因此保持活跃）。

        路由/规划仍看全量槽位（上下文理解不受影响）；只有建议合成（建议正文
        的事实面）用活跃集。
        """
        events = self.writer.store.read(session_id=self.session_id)
        anchor = 0
        for event in events:
            if event.type is EventType.TURN_ENDED:
                anchor = event.seq
        active: dict[str, Slot] = {}
        for event in events:
            if event.type is EventType.SLOT_UPDATED and event.seq > anchor:
                payload = event.payload
                name = str(payload.get("name") or "")
                active[name] = Slot(
                    name=name,
                    value=payload.get("value"),
                    source=str(payload.get("source") or "user"),
                )
        return active

    def _failed_step_count(self, run_id: str | None, evidence: EvidenceBundle) -> int:
        """系统行"N 步未成功"里的 N：优先数 run 的失败步（不受证据条数上限影响）。"""
        if run_id:
            run = self.world.runs.get(run_id)
            if run is not None:
                return sum(1 for state in run.steps.values() if state.status == StepStatus.FAILED)
        return sum(1 for item in evidence.items if item.status != "ok")

    def _evidence_bundle(self, run_id: str, plan: Any) -> EvidenceBundle:
        """从 ``step.finished`` 事件构造 ``EvidenceBundle``（失败步也带上）。

        同一 step 只保留最后一次执行；按计划的拓扑序排列，超过
        ``budget.evidence_max_steps`` 步时保留尾部，省掉的条数写进
        ``omitted_steps``（进 Propose 的 prompt）。
        """
        latest: dict[str, Any] = {}
        for event in self.writer.store.read(run_id=run_id):
            if event.type is not EventType.STEP_FINISHED:
                continue
            step_id = event.payload.get("step_id")
            if isinstance(step_id, str):
                latest[step_id] = event
        items = [self._evidence_item(latest[step.id]) for step in plan.order() if step.id in latest]
        limit = self.budget.evidence_max_steps
        omitted = max(0, len(items) - limit)
        kept = items[-limit:] if limit else []
        logsupport.event("evidence bundle", run=run_id, items=len(kept), omitted=omitted)
        return EvidenceBundle(run_id=run_id, items=tuple(kept), omitted_steps=omitted)

    def _evidence_item(self, event: Any) -> EvidenceItem:
        clip = self.budget.evidence_clip_chars
        observations: dict[str, str] = {}
        truncated: list[str] = []
        for key, value in (event.payload.get("observations") or {}).items():
            name = str(key)
            text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, default=str)
            if len(text) > clip:
                truncated.append(name)
            observations[name] = text[:clip]
        return EvidenceItem(
            step_id=event.payload.get("step_id", ""),
            seq=event.seq,
            status=event.payload.get("status", ""),
            observations=observations,
            truncated=tuple(truncated),
            artifact_ids=tuple(event.payload.get("artifact_refs") or ()),
        )

    # ------------------------------------------------------- 引用序号回填 --
    def _seq_index(self, run_id: str) -> tuple[dict[str, tuple[int, dict[str, Any]]], dict[tuple[str, str], int]]:
        """``(step_id -> (seq, observations))`` 与 ``(step_id, artifact_id) -> seq``。

        同一 step 多次执行时取**最后一次** ``step.finished``：引用要指向最终观测，
        而不是被重试覆盖掉的那一次。工件的序号来自 ``artifact.written``。
        """
        steps: dict[str, tuple[int, dict[str, Any]]] = {}
        artifacts: dict[tuple[str, str], int] = {}
        for event in self.writer.store.read(run_id=run_id):
            if event.type is EventType.STEP_FINISHED:
                step_id = event.payload.get("step_id")
                if isinstance(step_id, str):
                    steps[step_id] = (
                        event.seq,
                        dict(event.payload.get("observations") or {}),
                    )
            elif event.type is EventType.ARTIFACT_WRITTEN:
                artifact_id = event.payload.get("artifact_id")
                step_id = event.step_id or event.payload.get("step_id")
                if isinstance(artifact_id, str) and isinstance(step_id, str):
                    artifacts[(step_id, artifact_id)] = event.seq
        return steps, artifacts

    def backfill_citation_seqs(self, advice: Advice, run_id: str | None) -> Advice:
        """按 ``(step_id, field)`` 从 ``step.finished`` / artifact 回填 ``Citation.seq``。

        模型输出的 ``seq`` **一律丢弃**（模型看不到事件序号，给了就能伪造）；
        解析不到时保持 ``None``，交给 gate 的 ``citation_unresolved`` 判。
        """
        if not advice.refs:
            return advice
        steps, artifacts = self._seq_index(run_id) if run_id else ({}, {})
        refs: list[Citation] = []
        for citation in advice.refs:
            seq: int | None = None
            found = steps.get(citation.step_id)
            if found is not None and citation.field in found[1]:
                seq = found[0]
            elif (citation.step_id, citation.field) in artifacts:
                seq = artifacts[(citation.step_id, citation.field)]
            refs.append(replace(citation, seq=seq))
        return replace(advice, refs=tuple(refs))

    def _evidence_of(self, run_id: str | None) -> dict[str, Any]:
        if not run_id:
            return {"steps": []}
        clip = self.budget.evidence_clip_chars
        steps: list[dict[str, Any]] = []
        for event in self.writer.store.read(run_id=run_id):
            if event.type is not EventType.STEP_FINISHED:
                continue
            observations: dict[str, str] = {}
            for key, value in (event.payload.get("observations") or {}).items():
                text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, default=str)
                observations[key] = text[:clip]
            steps.append(
                {
                    "step_id": event.payload.get("step_id"),
                    "status": event.payload.get("status"),
                    "observations": observations,
                }
            )
        limit = self.budget.evidence_max_steps
        return {
            "run_id": run_id,
            "steps": steps[-limit:] if limit else [],
        }

    def _clarify_draft(self, draft: ClarifyDraft, decision: IntentDecision) -> TurnOutcome:
        if self.state.clarify_round >= self.budget.max_clarify_rounds:
            self.writer.emit(EventType.TURN_ENDED, {"outcome": "answered"})
            return TurnOutcome(
                status="answered",
                text="这个请求我还需要更多信息才能动手，但我们已经澄清了几轮还没有对齐。"
                "换个更具体的说法（要查什么、写到哪、哪一步先做），我再试一次。",
                decision=decision,
            )
        questions = list(draft.questions)[:3]
        # 记下 planner 问过的槽位名：下一轮用户的回答才允许写进这些槽。
        self._dynamic_slots.update(question.slot for question in questions)
        question = self._ask(questions, kind="planner_clarify")
        return self._needs_input(question, decision)

    def _reply_draft(self, draft: ReplyDraft, decision: IntentDecision) -> TurnOutcome:
        violations = scan_reply(draft.text)
        # 分级（D-057）：指令句硬拦；手写数字声明软——R3 本来就是未核验，照投。
        blocking = tuple(v for v in violations if v.code == "REPLY_DIRECTIVE")
        passed = not blocking
        self.writer.emit(
            EventType.GATE_CHECKED,
            {
                "profile": "reply",
                "pass": passed,
                "violations": [{"code": v.code, "rule_id": v.rule_id, "detail": v.detail} for v in violations],
                "ruleset": "reply.v8.1",
                "text_hash": digest_of(draft.text),
            },
        )
        if passed:
            self.writer.emit(
                EventType.ADVICE_DELIVERED,
                {
                    "advice": {"body": draft.text},
                    "mode": "reply",
                    "artifact_id": self._store_delivery_text(draft.text),
                    # R3：没有证据包、没有判据 → 只标注，不当通过（I3）。
                    "delivery": delivery_dict(
                        Delivery(
                            text=draft.text,
                            regime=Regime.UNVERIFIED,
                            checks=(CHECK_DIRECTIVES,),
                            fallback={"bool": False, "reason": ""},
                        )
                    ),
                },
            )
            self.writer.emit(EventType.TURN_ENDED, {"outcome": "answered"})
            return TurnOutcome(
                status="answered",
                text=draft.text,
                decision=decision,
                delivery=Delivery(text=draft.text, regime=Regime.UNVERIFIED, checks=(CHECK_DIRECTIVES,)),
            )
        # 命中指令性表述：落兜底文本，不让合规风险绕过闸门（数字声明已软放行）。
        safe = fallback(blocking)
        text = render(safe)
        delivery = Delivery(
            text=text,
            regime=Regime.VERIFIED,
            fallback={"bool": True, "reason": violations[0].code if violations else "reply_blocked"},
        )
        self.writer.emit(
            EventType.ADVICE_DELIVERED,
            {
                "advice": _advice_dict(safe),
                "mode": "reply_fallback",
                "artifact_id": self._store_delivery_text(text),
                "delivery": delivery_dict(delivery),
            },
        )
        self.writer.emit(EventType.TURN_ENDED, {"outcome": "answered"})
        return TurnOutcome(status="answered", text=text, decision=decision, delivery=delivery)

    def _advice_draft(self, draft: AdviceDraft, decision: IntentDecision) -> TurnOutcome:
        prose_claims = number_claims(reviewable_text(draft.advice))
        advice, slot_report = _render_advice_slots(draft.advice, None)
        verdict = cast(Any, self.gate).check(advice, framework_only=False)
        self._log_gate(verdict, session_only=True)
        self.writer.emit(
            EventType.GATE_CHECKED,
            self._gate_payload(verdict, advice_hash=digest_of(_advice_dict(advice))),
        )
        hard = [v for v in verdict.violations if v.code not in SOFT_VIOLATION_CODES]
        soft = [v for v in verdict.violations if v.code in SOFT_VIOLATION_CODES]
        unverified_reason = _unverified_reason(prose_claims, soft, slot_report.unresolved)
        outcome = (
            "fallback_framework" if hard else ("delivered_unverified" if unverified_reason else "delivered_grounded")
        )
        logsupport.event("advice outcome", session=self.session_id, outcome=outcome, violations=len(verdict.violations))
        if verdict.passed and not unverified_reason:
            text = render(advice)
            delivery = _advice_delivery(
                text,
                verdict,
                claims=tuple(Claim(kind="prose_number", ref="prose", value=claim_text) for claim_text in prose_claims),
            )
            self.writer.emit(
                EventType.ADVICE_DELIVERED,
                {
                    "advice": _advice_dict(advice),
                    "mode": "gated",
                    "partial": verdict.partial,
                    "fallback": _fallback_dict(verdict.fallback),
                    "artifact_id": self._store_delivery_text(text),
                    "delivery": delivery_dict(delivery),
                },
            )
            self.writer.emit(EventType.TURN_ENDED, {"outcome": "answered"})
            return TurnOutcome(status="answered", text=text, decision=decision, delivery=delivery)
        if hard:
            # 硬边界（证据不齐）：一次裁决，直接落兜底（fail-closed）。
            safe = fallback(hard)
            text = render(safe)
            delivery = _advice_delivery(text, verdict)
        else:
            # 软违规/手写数字/槽位缺数据：照投建议，降档 unverified（D-057）。
            if unverified_reason:
                advice = _append_system_line(advice, _unverified_note(prose_claims, soft, slot_report.unresolved))
            text = render(advice)
            delivery = _advice_delivery(
                text,
                verdict,
                unverified_reason=unverified_reason,
                claims=tuple(Claim(kind="prose_number", ref="prose", value=claim_text) for claim_text in prose_claims),
            )
        self.writer.emit(
            EventType.ADVICE_DELIVERED,
            {
                "advice": _advice_dict(safe),
                "mode": "fallback",
                "partial": verdict.partial,
                "fallback": _fallback_dict(verdict.fallback),
                "artifact_id": self._store_delivery_text(text),
                "delivery": delivery_dict(delivery),
            },
        )
        self.writer.emit(EventType.TURN_ENDED, {"outcome": "answered"})
        return TurnOutcome(status="answered", text=text, decision=decision, delivery=delivery)

    def _log_gate(self, verdict: Any, *, run_id: str | None = None, session_only: bool = False) -> None:
        """gate 结论进日志：通过一行，违规逐条（为什么被拦一目了然）。"""
        fields: dict[str, Any] = {"mode": verdict.mode}
        if run_id:
            fields["run"] = run_id
        if verdict.passed:
            logsupport.event("gate pass", session=self.session_id, **fields)
            return
        for violation in verdict.violations:
            logsupport.warn(
                "gate violation",
                session=self.session_id,
                code=violation.code,
                rule=violation.rule_id,
                detail=violation.detail,
                **({"run": run_id} if run_id else {}),
            )
        if session_only:
            logsupport.event(
                "advice fallback delivered",
                session=self.session_id,
                fallback=verdict.fallback.reason if verdict.fallback else "-",
            )

    def _gate_payload(
        self,
        verdict: Any,
        *,
        advice_hash: str = "",
        trigger: str | None = None,
    ) -> dict[str, Any]:
        """``gate.checked`` 的公共载荷：只复制 gate 的结论，不在这里重算。

        ``trigger`` 只由 E19 的 ``_compose_advice`` 传入（``intent`` / ``then``）；
        其它路径不写这个键，事件里就不会出现"没有触发的触发方式"。
        """
        payload: dict[str, Any] = {
            "profile": verdict.profile,
            "pass": verdict.passed,
            "violations": [{"code": v.code, "rule_id": v.rule_id, "detail": v.detail} for v in verdict.violations],
            "ruleset": verdict.ruleset,
            "mode": verdict.mode,
            "partial": verdict.partial,
            "fallback": _fallback_dict(verdict.fallback),
            "citations": [_citation_dict(c) for c in verdict.citations],
        }
        if advice_hash:
            payload["advice_hash"] = advice_hash
        if trigger is not None:
            payload["trigger"] = trigger
        return payload

    # ------------------------------------------------------------------ 人工 --
    def _restore_resume_context(self, run_id: str, context: Any) -> None:
        """resume 失败/仍等待时把 turn 上下文放回，避免下次降级成空决策（RVW-16）。"""
        if context is not None:
            self._pending_turns[run_id] = context

    def resume_run(self, run_id: str, decision: str = "approve", *, comment: str = "") -> TurnOutcome:
        run = self.world.runs[run_id]
        if run.status in (RunStatus.COMPLETED, RunStatus.FAILED, RunStatus.CANCELLED):
            # 终态 run 不可 resume：取消后旧 token 的 approve 必须被拒（D-028）。
            raise RunStateError(f"run {run_id} is already {run.status}")
        if not run.approval:
            raise RunStateError(f"run {run_id} has no pending approval")
        context = self._pending_turns.pop(run_id, None)
        token = run.approval["token"]
        step_id = run.approval["step_id"]
        ok = self.human.resolve(run_id, token, decision, comment=comment)
        if not ok:
            # token 过期/重复：恢复上下文不能丢，否则下次成功解析只能降级成空决策（RVW-16）。
            self._restore_resume_context(run_id, context)
            return TurnOutcome(status=RunStatus.WAITING_HUMAN, run_id=run_id)

        # 拒绝：这一步不做，整个 run 就此结束。不能让它回到"再问一次确认"的死循环。
        if decision == "reject":
            state = run.steps.get(step_id)
            if state is not None and state.status == StepStatus.RUNNING:
                # in-doubt 的步骤停在 running：先作废（running→stale→pending），再跳过。
                # 直接 pending→skipped 不是合法转移，硬跳会写一条 illegal 事件然后抛。
                self.writer.emit(
                    EventType.STEP_INVALIDATED,
                    {"step_id": step_id, "reason": "rejected_in_doubt"},
                    run_id=run_id,
                    step_id=step_id,
                )
                self.writer.step_to(run_id, step_id, StepStatus.PENDING, "rejected_in_doubt")
            self.writer.step_to(run_id, step_id, StepStatus.SKIPPED, "rejected_by_human")
            self.writer.emit(EventType.RUN_FAILED, {"reason": "rejected_by_human"}, run_id=run_id)
            return TurnOutcome(
                status="answered",
                run_id=run_id,
                text="好的，这一步我跳过了，这次任务就停在这里。需要我做别的事随时说。",
            )

        if decision == "amend":
            # amend 不是 approve：不能用原参数恢复执行（RVW-23）。停在等待人确认，
            # 由后续带新参数的重新规划路径接手；绝不折叠成 approved={step_id}。
            self._restore_resume_context(run_id, context)
            return TurnOutcome(status=RunStatus.WAITING_HUMAN, run_id=run_id)

        approved = frozenset({step_id})
        outcome = self.runner.resume(run_id, approved_steps=approved)
        if outcome.status == RunStatus.WAITING_HUMAN:
            self._restore_resume_context(run_id, context)
            return TurnOutcome(status=RunStatus.WAITING_HUMAN, run_id=run_id, result=outcome.result)
        if outcome.status == RunStatus.CANCELLED:
            # 审批/恢复窗口里被取消（D-028）：resume 的一致收尾——通知、不合成。
            self._emit_cancel_notice()
            return TurnOutcome(status="answered", run_id=run_id, text=_CANCEL_NOTICE)

        # 恢复到终态的收尾与首次执行路径共用同一实现（_finalize_terminal）：
        # E19 挂起不合成、恢复后到终态再合成（D-002 / D-022）；R2 复述投递（D-042 / I8）。
        # 修复前这里只回 result.summary（无档位、无投递事件），用户裁决完拿不到总结
        # （2026-11-21 用户报告）。上下文丢了就从事件日志取原文；decision 也丢了时
        # 只剩 `then` 可用（与原文降级的边界一致）。
        decision_obj, text = context if context is not None else (None, self._last_turn_text())
        return self._finalize_terminal(decision_obj, text, outcome, plan=self.world.runs[run_id].plan, run_id=run_id)

    def _history_lines(self, *, limit: int = 8) -> list[str]:
        """D-030 L1/M4-A：最近窗口的对话原文行 + 旧轮收敛计数行（规则生成、零模型）。

        历史数据来自 fold（事件日志），这里只做格式化与窗口裁剪。
        """
        history = list(self.state.history)
        window = history[-limit:]
        lines = [f"{entry['role']}: {entry['text']}" for entry in window]
        older = len(history) - len(window)
        if older > 0:
            lines.insert(0, f"（更早 {older} 条已略，事件日志可查）")
        return lines

    # ---------------------------------------------------------- 投递全文落盘 --
    def _store_delivery_text(self, text: str) -> str | None:
        """缺口 5：投递全文落产物库，事件里只留 artifact_id（正文可按 id 取回）。

        未注入 artifacts 的测试/手工装配跳过——产物库是可选依赖，投递不是。
        """
        if self.artifacts is None:
            return None
        return cast(str, self.artifacts.put_text(text).artifact_id)

    # ---------------------------------------------------------------- cancel --
    def _reap_expired_approvals(self) -> None:
        """TTL 过期的挂起 run 自动取消（BUG2-08 余项 / 架构 §3.2 TTL 行）。

        每个 turn 边界扫一次——确定性、无后台线程；语义完全复用 cancel_run
        的 waiting_human 分支（D-028：run.cancelled + token 作废 + reply 通知）。
        """
        with self.world.lock:  # D-045：快照与 Writer 的写互斥
            pending = [
                (run_id, run.approval)
                for run_id, run in self.world.runs.items()
                if run.status == RunStatus.WAITING_HUMAN and run.approval
            ]
        for run_id, approval in pending:
            expires_at = float((approval or {}).get("expires_at") or 0.0)
            if expires_at and time.time() > expires_at:
                self.cancel_run(run_id, reason="ttl_expired")

    def _writer_for_run(self, run_id: str) -> Writer:
        """跨会话入口：按 run 的 owner 打戳，不盖默认会话的 id（RVW-15）。"""

        owner = owner_session_id(self.writer.store.read(run_id=run_id), run_id)
        if owner is not None and owner != self.writer.session_id:
            return Writer(self.writer.store, self.world, owner)
        return self.writer

    def cancel_run(self, run_id: str, reason: str = "user cancelled") -> TurnOutcome:
        """取消入口（D-028）：按 run 当前状态分派，事件只写一次。

        - completed / failed → RuntimeError（入口映射 409）：终态不可取消；
        - cancelled → 幂等：返回当前态，不落第二条事件；
        - waiting_human → 直接落 run.cancelled + reply 通知（没有循环可协作；
          原 turn 已以 handed_off 结束，这里不写 turn 事件）；
        - running / planning → runner.cancel 设标记，`drive` 在步边界消费，
          消费方负责 run.cancelled 与通知（边界取消，S2）。
        """
        run = self.world.runs[run_id]
        if run.status in (RunStatus.COMPLETED, RunStatus.FAILED):
            raise RunStateError(f"run {run_id} is already {run.status}")
        if run.status == RunStatus.CANCELLED:
            return TurnOutcome(status="answered", run_id=run_id, text=_CANCEL_NOTICE)
        if run.status == RunStatus.WAITING_HUMAN:
            self._writer_for_run(run_id).emit(EventType.RUN_CANCELLED, {"reason": reason}, run_id=run_id)
            self._emit_cancel_notice()
            self._pending_turns.pop(run_id, None)
            return TurnOutcome(status="answered", run_id=run_id, text=_CANCEL_NOTICE)
        # running / planning：协作取消；这里不写事件，顺序由 runner 保证。
        self.runner.cancel(run_id, reason)
        return TurnOutcome(
            status="answered",
            run_id=run_id,
            text="取消已请求：当前步骤完成后停止。",
        )

    def _emit_cancel_notice(self) -> None:
        """U2 收尾（D-028）：取消没有结论，给会话流一条 reply 通知。

        复用 reply 侧的合规扫描与事件形状（gate.checked{profile:reply} +
        advice.delivered{mode:reply}），不发明新事件形状；**不带 run_id**——
        run.cancelled 已把 run 送进终态，带 run_id 的事件会被 I1 终态守卫吸收。
        """
        violations = scan_reply(_CANCEL_NOTICE)
        self.writer.emit(
            EventType.GATE_CHECKED,
            {
                "profile": "reply",
                "pass": not violations,
                "violations": [{"code": v.code, "rule_id": v.rule_id, "detail": v.detail} for v in violations],
                "ruleset": "reply.v8.1",
                "text_hash": digest_of(_CANCEL_NOTICE),
            },
        )
        self.writer.emit(
            EventType.ADVICE_DELIVERED,
            {
                "advice": {"body": _CANCEL_NOTICE},
                "mode": "reply",
                "delivery": delivery_dict(
                    Delivery(
                        text=_CANCEL_NOTICE,
                        regime=Regime.VERIFIED,
                        fallback={"bool": True, "reason": "cancelled"},
                    )
                ),
            },
        )

    def _last_turn_text(self) -> str:
        """从事件日志取本轮原文（恢复时进程可能已经重启，内存上下文会丢）。"""
        for event in reversed(self.writer.store.read(session_id=self.session_id)):
            if event.type is EventType.TURN_RECEIVED:
                text = event.payload.get("text")
                return text if isinstance(text, str) else ""
        return ""

    # ---------------------------------------------------------------- helper --
    def _needs_input(self, question: Question | None, decision: IntentDecision) -> TurnOutcome:
        self.writer.emit(EventType.TURN_ENDED, {"outcome": "needs_input"})
        return TurnOutcome(status="needs_input", question=question, decision=decision)

    def _ask_path_choice(self) -> Question:
        question = Question(
            slot=PATH_SLOT,
            text="你是想要一个判断/建议，还是要我真的去执行？",
            options=("要建议（给判断框架）", "要执行（真的去跑）"),
        )
        self._ask([question], kind="path_choice")
        return question

    def _ask(self, questions: Sequence[Question], *, kind: str) -> Question | None:
        if not questions:
            return None
        self.writer.emit(
            EventType.CLARIFY_ASKED,
            {
                "round": self.state.clarify_round + 1,
                "kind": kind,
                "questions": [{"slot": q.slot, "text": q.text, "options": list(q.options)} for q in questions],
            },
        )
        self._pending = questions[0]
        return questions[0]


def _citation_dict(citation: Citation) -> dict[str, Any]:
    """引用落事件：**保留 seq**（grounding §2.1 / §4，C3-01）。"""
    return {
        "step_id": citation.step_id,
        "field": citation.field,
        "label": citation.label,
        "seq": citation.seq,
    }


def _fallback_dict(fallback_record: Any) -> dict[str, Any]:
    """``fallback{bool, reason}``，与 mode 正交（grounding §3 T1 / §4）。"""
    if fallback_record is None:
        return {"bool": False, "reason": ""}
    return {"bool": True, "reason": fallback_record.reason}


def _append_system_line(advice: Advice, line: str) -> Advice:
    """把系统生成的一行追加到**系统声明段**（不是模型正文），再交给 render。

    #16 的"N 步未成功"由 Session 写：模型输出里没有这一行，投递文本里有。
    """
    base = advice.disclaimer.strip() or DEFAULT_DISCLAIMER
    return replace(advice, disclaimer=f"{base}\n{line}")


def _advice_dict(advice: Advice) -> dict[str, Any]:
    return {
        "info": list(advice.info),
        "risks": list(advice.risks),
        "framework": list(advice.framework),
        "refs": [_citation_dict(citation) for citation in advice.refs],
        "sources": list(advice.sources),
        "disclaimer": advice.disclaimer,
        "body": advice.body,
    }


def _render_advice_slots(advice: Advice, evidence: EvidenceBundle | None) -> tuple[Advice, SlotReport]:
    """建议五字段里的槽位 → 证据观测值（D-057）。

    只从 ``status == "ok"`` 的步骤取数（失败步骤的输出不可信，D-056 同款纪律）；
    解析成功的步骤自动补进 refs（**槽位引用即引用**——no_citation 在槽位场景
    构造性满足）。没有证据包（advise 模式）时任何槽位都解析失败 →（数据缺失）
    + unverified 照投。
    """

    resolver = {}
    for item in (evidence.items if evidence is not None else ()):
        if item.status != "ok":
            continue
        obs = dict(item.observations)
        # 按模型所见的事实包形状构造（observations 别名自指，双兼容写法）。
        resolver[item.step_id] = {**obs, "observations": obs}
    resolved: list[tuple[str, str]] = []
    unresolved: list[str] = []

    def _render(text: str) -> str:
        out, report = render_slots(text, resolver)
        resolved.extend(report.resolved)
        unresolved.extend(report.unresolved)
        return out

    rendered = replace(
        advice,
        body=_render(advice.body),
        info=tuple(_render(part) for part in advice.info),
        risks=tuple(_render(part) for part in advice.risks),
        framework=tuple(_render(part) for part in advice.framework),
    )
    existing = {(citation.step_id, citation.field) for citation in rendered.refs}
    new_refs = rendered.refs + tuple(
        Citation(step_id=step, field=field, label="", seq=None)
        for step, field in dict.fromkeys(resolved)
        if (step, field) not in existing
    )
    report = SlotReport(
        resolved=tuple(dict.fromkeys(resolved)),
        unresolved=tuple(dict.fromkeys(unresolved)),
    )
    return replace(rendered, refs=new_refs), report


def _unverified_reason(
    prose_claims: Sequence[str],
    soft_violations: Sequence[Any],
    unresolved_slots: Sequence[str],
) -> str:
    """软违规/手写数字/槽位缺数据 → unverified 的 reason（D-057）；硬边界返回空。"""

    parts: list[str] = []
    if soft_violations:
        parts.append("soft:" + ",".join(v.code for v in soft_violations))
    if prose_claims:
        parts.append("prose_numbers:" + ",".join(prose_claims[:8]))
    if unresolved_slots:
        parts.append("slots_unresolved:" + ",".join(unresolved_slots[:8]))
    return ";".join(parts)


def _unverified_note(
    prose_claims: Sequence[str],
    soft_violations: Sequence[Any],
    unresolved_slots: Sequence[str],
) -> str:
    """投递文本尾部系统免责注：如实列出未核对的因素（用户裁决 2026-11-21）。"""

    bits: list[str] = []
    if soft_violations:
        bits.append("引用核对未过：" + "；".join(v.code for v in soft_violations))
    if prose_claims:
        bits.append("手写数字未核对：" + "、".join(prose_claims[:8]))
    if unresolved_slots:
        bits.append("槽位缺数据：" + "、".join(unresolved_slots[:8]))
    return f"注：以下内容未经核对——{'；'.join(bits)}。以工具原始数据为准，详情见后端日志。"


def _advice_delivery(
    text: str, verdict: Any, *, unverified_reason: str = "", claims: tuple[Claim, ...] = ()
) -> Delivery:
    """gate 裁决 + 文本 → Delivery（R2 接地 / R3 未核验 / 兜底 verified）。

    - 过闸且有引用、无未核验因素：``grounded``，checks 记 ``citations.grounded``，
      grounds 是引用 seq；
    - 过闸无引用（framework）/ 软违规照投 / 手写数字（D-057）：``unverified``
      ——没有可核对来源或来源未过账；grounds 只带真实解析到的引用 seq；
    - 硬违规（证据不齐）：投递兜底模板（代码文本），``verified`` + ``fallback``。
    """

    citations = tuple(getattr(verdict, "citations", ()) or ())
    grounds = tuple(citation.seq for citation in citations if getattr(citation, "seq", None) is not None)
    if not getattr(verdict, "passed", False) and not unverified_reason:
        codes = tuple(getattr(v, "code", "") for v in (getattr(verdict, "violations", ()) or ()))
        return Delivery(
            text=text,
            regime=Regime.VERIFIED,
            fallback={"bool": True, "reason": codes[0] if codes else "gate_blocked"},
        )
    grounded = bool(getattr(verdict, "passed", False)) and bool(citations) and not unverified_reason
    checks = (CHECK_CITATIONS,) if grounded else ()
    return Delivery(
        text=text,
        regime=Regime.GROUNDED if grounded else Regime.UNVERIFIED,
        checks=checks,
        grounds=grounds,
        fallback={"bool": False, "reason": unverified_reason},
        claims=claims,
    )


def _is_outage(exc: BaseException) -> bool:
    """模型层不可用：``PlanDraftError.outage`` 优先，其次原始 ``ModelUnavailable``。"""
    return bool(getattr(exc, "outage", False)) or _is_model_outage(exc)


def _is_model_outage(exc: BaseException) -> bool:
    """模型层故障（没接模型 / 配额 / 网络 / 鉴权），不是计划草稿质量问题。"""
    from ..ports import ModelUnavailable

    if isinstance(exc, ModelUnavailable):
        return True
    try:
        from ..agent.model import ModelCallFailed

        return isinstance(exc, ModelCallFailed)
    except ImportError:  # 模型层没装
        return False


def _is_planning_failure(exc: BaseException) -> bool:
    """只把人可恢复的规划失败转成人话；真正的 bug 继续抛。"""
    from ..ports import ModelUnavailable

    if isinstance(exc, (ModelUnavailable, PlanningError)):
        return True
    try:
        from ..agent.llm_planner import PlanDraftError

        return isinstance(exc, PlanDraftError)
    except ImportError:  # llm_planner 模块不可用（防御性守卫；正常装配已接入）
        return False
