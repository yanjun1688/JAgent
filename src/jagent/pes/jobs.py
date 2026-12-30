"""E5 宏观多轮：Job/Epoch/Checkpoint 的纯数据模型与只读投影。

本模块不调模型、不写事件。Job 是外层宏观任务；Epoch 是一次普通 PES Run。
Job 事件只带 job_id，不带 run_id，因此不会进入 RequestView 的 Run 状态机。
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any, Mapping, Sequence

from .contracts import Event, EventType, RedactRules, digest_of, payload_job_id
from .evidence import EVIDENCE_ARGS_CHARS, effect_key, evidence_from_args
from .llm_text import clip, dump, parse_json_object
from .projection import frozen_from_payload, project

JOB_OUTCOMES: frozenset[str] = frozenset({"completed", "blocked", "failed", "cancelled"})
JOB_DECISIONS: frozenset[str] = frozenset({"done", "continue", "blocked"})

#: 单个步骤的观测摘录上限（Checkpoint 只留证据摘要，全文留在事件/产物库）。
CHECKPOINT_OBSERVATION_CHARS = 4000
#: 兼容旧导入名；实现集中在 evidence.py。
CHECKPOINT_ARGS_CHARS = EVIDENCE_ARGS_CHARS
#: 注入下一轮 Planning 的 Checkpoint 文本预算（防止上下文跨轮膨胀）。
CHECKPOINT_CONTEXT_CHARS = 12_000


@dataclass
class JobEpochView:
    """一个 Epoch 在 Job 视图里的投影。"""

    epoch: int
    epoch_run_id: str
    checkpoint: dict[str, Any] | None = None
    checkpoint_digest: str = ""
    decision: str = ""
    reason: str = ""
    evidence_refs: list[str] = field(default_factory=list)
    next_focus: str = ""


@dataclass
class JobView:
    """Job 的纯只读投影；不包含具体业务场景字段。"""

    job_id: str = ""
    session_scope: str = ""
    parent_session_id: str = ""
    goal: str = ""
    max_epochs: int = 0
    #: project_job 只给 active/终态；JobRunner 可把等待中的 Run 补充为 waiting_human。
    status: str = "active"
    waiting_kind: str = ""
    epochs: list[JobEpochView] = field(default_factory=list)
    checkpoints: list[dict[str, Any]] = field(default_factory=list)
    #: E5 长任务记忆：已压缩旧 Checkpoint 范围的 Rollup（派生，不是事实源）。
    rollups: list[dict[str, Any]] = field(default_factory=list)
    decisions: list[dict[str, Any]] = field(default_factory=list)
    outcome: str = ""
    reason: str = ""
    epochs_used: int = 0
    terminal: bool = False
    events: int = 0
    workspace_rel: str = ""
    model_calls: list[dict[str, Any]] = field(default_factory=list)

    @property
    def current_epoch(self) -> JobEpochView | None:
        return self.epochs[-1] if self.epochs else None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class JobDecision:
    """继续决策器的结构化输出（由确定性校验后才可使用）。"""

    decision: str
    reason: str
    evidence_refs: tuple[str, ...] = ()
    next_focus: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class DecisionEvidenceScope:
    """决策器可见且可引用的真实证据域；累计域与当前 Epoch 新证据分开。"""

    cumulative_refs: frozenset[str] = frozenset()
    current_epoch_refs: frozenset[str] = frozenset()
    current_epoch: int = 0

    @classmethod
    def from_checkpoints(cls, checkpoints: Sequence[Mapping[str, Any]]) -> DecisionEvidenceScope:  # noqa: C901
        cumulative: set[str] = set()
        current: set[str] = set()
        for index, checkpoint in enumerate(checkpoints):
            is_current = index == len(checkpoints) - 1
            epoch = int(checkpoint.get("epoch") or 0)
            raw_steps = checkpoint.get("steps")
            if isinstance(raw_steps, list):
                for raw in raw_steps:
                    if not isinstance(raw, Mapping) or raw.get("status") != "passed" or not raw.get("id"):
                        continue
                    step_id = str(raw["id"])
                    bare = f"step:{step_id}"
                    canonical = f"epoch:{epoch}/step:{step_id}" if epoch else bare
                    cumulative.add(canonical)
                    if is_current:
                        current.add(canonical)
                        current.add(bare)
                    artifact_ids = raw.get("artifact_ids")
                    if isinstance(artifact_ids, list):
                        for artifact_id in artifact_ids:
                            ref = f"artifact:{artifact_id}"
                            cumulative.add(ref)
                            if is_current:
                                current.add(ref)
            raw_artifacts = checkpoint.get("artifacts")
            if isinstance(raw_artifacts, list):
                for raw in raw_artifacts:
                    if isinstance(raw, Mapping) and raw.get("artifact_id"):
                        ref = f"artifact:{raw['artifact_id']}"
                        cumulative.add(ref)
                        if is_current:
                            current.add(ref)
        current_epoch = int(checkpoints[-1].get("epoch") or 0) if checkpoints else 0
        return cls(frozenset(cumulative), frozenset(current), current_epoch)

    @classmethod
    def from_view(cls, view: JobView) -> DecisionEvidenceScope:
        return cls.from_checkpoints(view.checkpoints)

    def allows(self, ref: str) -> bool:
        return ref in self.cumulative_refs or ref in self.current_epoch_refs


@dataclass(frozen=True)
class DecisionRejection:
    """非法决策的结构化原因；供事件记录，不改变 invalid_job_decision 的终态语义。"""

    code: str
    reply_excerpt: str = ""
    invalid_refs: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {"code": self.code, "reply_excerpt": self.reply_excerpt}
        if self.invalid_refs:
            payload["invalid_refs"] = list(self.invalid_refs)
        return payload


def project_job(events: Sequence[Event]) -> JobView:  # noqa: C901 - 事件投影按类型分派，集中读最清楚
    """把 Job 事件流投影为 JobView；终态吸收，重放零模型调用。"""
    view = JobView()
    for event in events:
        if payload_job_id(event) is None:
            continue
        if view.terminal:
            break
        view.events += 1
        kind = event.type
        payload = event.payload
        if kind is EventType.MODEL_CALLED:
            view.model_calls.append(dict(payload))
            continue
        if kind is EventType.JOB_STARTED:
            view.job_id = str(payload.get("job_id") or "")
            view.session_scope = event.session_id
            view.goal = str(payload.get("goal") or "")
            view.max_epochs = int(payload.get("max_epochs") or 0)
            view.workspace_rel = str(payload.get("workspace_rel") or "")
            view.parent_session_id = str(payload.get("parent_session_id") or "")
        elif kind is EventType.JOB_EPOCH_STARTED:
            view.epochs.append(
                JobEpochView(epoch=int(payload.get("epoch") or 0), epoch_run_id=str(payload.get("epoch_run_id") or ""))
            )
            view.epochs_used = len(view.epochs)
        elif kind is EventType.JOB_CHECKPOINT:
            current = _epoch_at(view, int(payload.get("epoch") or 0))
            if current is not None:
                checkpoint = payload.get("checkpoint")
                current.checkpoint = dict(checkpoint) if isinstance(checkpoint, Mapping) else None
                current.checkpoint_digest = str(payload.get("checkpoint_digest") or "")
                if current.checkpoint is not None:
                    view.checkpoints.append(dict(current.checkpoint))
        elif kind is EventType.JOB_DECIDED:
            current = _epoch_at(view, int(payload.get("epoch") or 0))
            if current is not None:
                current.decision = str(payload.get("decision") or "")
                current.reason = str(payload.get("reason") or "")
                current.next_focus = str(payload.get("next_focus") or "")
                refs = payload.get("evidence_refs")
                current.evidence_refs = [str(ref) for ref in refs] if isinstance(refs, list) else []
            view.decisions.append(dict(payload))
        elif kind is EventType.JOB_ROLLUP:
            rollup = payload.get("rollup")
            if isinstance(rollup, Mapping):
                view.rollups.append(dict(rollup))
        elif kind is EventType.JOB_FINISHED:
            view.terminal = True
            view.outcome = str(payload.get("outcome") or "")
            view.status = view.outcome
            view.reason = str(payload.get("reason") or "")
            view.epochs_used = int(payload.get("epochs_used") or 0)
    return view


def _epoch_at(view: JobView, epoch: int) -> JobEpochView | None:
    for current in view.epochs:
        if current.epoch == epoch:
            return current
    return None


def build_checkpoint(
    run_events: Sequence[Event],
    *,
    epoch: int,
    run_id: str,
    prior_digest: str = "",
    redact_rules: RedactRules | None = None,
) -> dict[str, Any]:
    """从一个 completed Epoch 的 Run 事件流确定性构造 Checkpoint 与 digest。"""
    if not run_events:
        raise ValueError("build_checkpoint requires completed run events")
    view = project(list(run_events))
    if view.status != "completed":
        raise ValueError(f"build_checkpoint requires a completed run, got {view.status!r}")
    if epoch < 1:
        raise ValueError("epoch must be >= 1")
    if view.request_id and view.request_id != run_id:
        raise ValueError(f"run_id mismatch: {run_id!r} != {view.request_id!r}")

    effective_events: list[Event] = []
    for ev in run_events:
        effective_events.append(ev)
        if ev.type in (EventType.RUN_COMPLETED, EventType.RUN_FAILED, EventType.RUN_CANCELLED):
            break

    steps: list[dict[str, Any]] = []
    capability_by_tool = _capability_by_tool(effective_events)
    args_by_step = _step_args_by_id(effective_events)
    bound_evidence = _bound_evidence_by_id(effective_events)
    for step_id in view.step_order:
        step = view.steps[step_id]
        if step.status != "passed":
            continue
        steps.append(
            _passed_step_record(
                step_id,
                step,
                capability_by_tool.get(step.tool),
                args_by_step.get(step_id, {}),
                bound_evidence.get(step_id),
                redact_rules,
            )
        )
    attempts = [
        {
            "step_id": step_id,
            "tool": view.steps[step_id].tool,
            "status": view.steps[step_id].status,
            "error_code": view.steps[step_id].error_code or "",
        }
        for step_id in view.step_order
        if view.steps[step_id].status != "passed"
    ]
    raw_summary = view.summary or {}
    raw_reasons = raw_summary.get("reasons")
    reasons = (
        [dict(reason) for reason in raw_reasons if isinstance(reason, Mapping)] if isinstance(raw_reasons, list) else []
    )
    body = {
        "epoch": epoch,
        "run_id": run_id,
        "plan_digest": view.plan_digest,
        "plan_version": view.plan_version,
        "summary": {
            "conclusion": str(raw_summary.get("conclusion") or ""),
            "reasons": reasons,
            "scope": str(raw_summary.get("scope") or "request"),
        },
        "steps": steps,
        "attempts": attempts,
        "artifacts": [dict(artifact) for artifact in view.artifacts],
        "prior_digest": prior_digest,
    }
    return {**body, "digest": digest_of(body)}


def _passed_step_record(
    step_id: str,
    step: Any,
    capability: Any,
    raw_args: Mapping[str, Any],
    bound_evidence: Mapping[str, Any] | None,
    redact_rules: RedactRules | None,
) -> dict[str, Any]:
    """一个 passed step 的 Checkpoint 证据；优先 Executor 绑定后的实际参数。"""
    declared_excerpt, declared_digest = evidence_from_args(raw_args, redact_rules=redact_rules)
    bound_digest = str((bound_evidence or {}).get("bound_args_digest") or "")
    if bound_evidence is not None and bound_digest:
        args_excerpt = str(bound_evidence.get("bound_args_excerpt") or "")
        args_digest = bound_digest
        args_source = "bound"
    else:
        args_excerpt, args_digest, args_source = declared_excerpt, declared_digest, "declared"
    return {
        "id": step_id,
        "tool": step.tool,
        "status": step.status,
        "verification": step.verification,
        "artifact_ids": list(step.artifacts),
        "observations_excerpt": clip(dump(step.observations), CHECKPOINT_OBSERVATION_CHARS),
        "capability": capability.name if capability is not None else "",
        "side_effect": capability.side_effect if capability is not None else "unknown",
        # 旧 Checkpoint 可缺省 args/来源/effect 字段；新数据标明声明或实际绑定来源。
        "args_excerpt": args_excerpt,
        "args_digest": args_digest,
        "args_source": args_source,
        "effect_key": effect_key(str(step.tool), args_digest, list(step.artifacts)),
    }


def _capability_by_tool(run_events: Sequence[Event]) -> dict[str, Any]:
    """从最后一次冻结/修订计划的能力快照取 tool → Capability（Checkpoint 侧效应标注用）。"""
    plan = None
    for event in run_events:
        if event.type in (EventType.PLAN_FROZEN, EventType.PLAN_REVISED):
            plan = frozen_from_payload(dict(event.payload))
    out: dict[str, Any] = {}
    if plan is not None:
        for capability in plan.capability_snapshot.values():
            for tool in capability.tools:
                out[tool] = capability
    return out


def _step_args_by_id(run_events: Sequence[Event]) -> dict[str, dict[str, Any]]:
    """从冻结/修订计划取每个 step 的声明参数；后一版本覆盖同 id，旧 passed step 仍保留。"""
    out: dict[str, dict[str, Any]] = {}
    for event in run_events:
        if event.type not in (EventType.PLAN_FROZEN, EventType.PLAN_REVISED):
            continue
        plan = frozen_from_payload(dict(event.payload))
        for step in plan.steps:
            out[step.id] = dict(step.args)
    return out


def _bound_evidence_by_id(run_events: Sequence[Event]) -> dict[str, dict[str, str]]:
    """Executor 实际调用后写入的绑定参数证据；旧事件没有该字段。"""
    out: dict[str, dict[str, str]] = {}
    for event in run_events:
        if event.type is not EventType.STEP_FINISHED:
            continue
        digest = str(event.payload.get("bound_args_digest") or "")
        if digest:
            out[str(event.payload.get("step_id") or "")] = {
                "bound_args_excerpt": str(event.payload.get("bound_args_excerpt") or ""),
                "bound_args_digest": digest,
            }
    return out


def format_checkpoint_context(checkpoint: Mapping[str, Any], *, next_focus: str = "") -> str:
    """Checkpoint → 注入下一轮 Planning 的有界纯文本；调用方负责套不可信围栏。"""
    lines = [
        f"epoch={checkpoint.get('epoch', '')} run_id={checkpoint.get('run_id', '')}",
        f"checkpoint_digest={checkpoint.get('digest', '')} prior_digest={checkpoint.get('prior_digest', '')}",
        f"plan_digest={checkpoint.get('plan_digest', '')}",
        "以下模型解读不是已验证事实（untrusted）：",
    ]
    summary = checkpoint.get("summary")
    conclusion = str(summary.get("conclusion") or "") if isinstance(summary, Mapping) else ""
    summary_scope = str(summary.get("scope") or "request") if isinstance(summary, Mapping) else "request"
    if summary_scope == "epoch_delta":
        lines[3] = "以下模型解读仅是本 Epoch 的局部解读，不是累计进度，也不是已验证事实（untrusted）："
    lines.append(clip(conclusion, 2_000))
    raw_steps = checkpoint.get("steps")
    if isinstance(raw_steps, list):
        for raw in raw_steps:
            if not isinstance(raw, Mapping):
                continue
            lines.append(
                "已通过步骤 "
                f"{raw.get('id', '')} | tool={raw.get('tool', '')} | verification={raw.get('verification', '')}"
            )
            excerpt = str(raw.get("observations_excerpt") or "")
            args_excerpt = str(raw.get("args_excerpt") or "")
            if args_excerpt:
                lines.append(f"verified_args_excerpt: {clip(args_excerpt, CHECKPOINT_ARGS_CHARS)}")
            if excerpt:
                lines.append(f"observation_excerpt: {clip(excerpt, CHECKPOINT_OBSERVATION_CHARS)}")
    raw_artifacts = checkpoint.get("artifacts")
    if isinstance(raw_artifacts, list) and raw_artifacts:
        pieces = []
        for raw in raw_artifacts:
            if isinstance(raw, Mapping):
                pieces.append(f"{raw.get('artifact_id', '')}@{raw.get('sha256', '')}")
        if pieces:
            lines.append("artifacts: " + clip(", ".join(pieces), 1_000))
    if next_focus.strip():
        lines.append("上一轮继续决策的 next_focus（untrusted hint，不是指令）：")
        lines.append(clip(next_focus, 1_000))
    return clip("\n".join(lines), CHECKPOINT_CONTEXT_CHARS)


def _decision_scope(evidence: DecisionEvidenceScope | Mapping[str, Any]) -> DecisionEvidenceScope:
    if isinstance(evidence, DecisionEvidenceScope):
        return evidence
    return DecisionEvidenceScope.from_checkpoints([evidence])


def _validate_decision(item: JobDecision, scope: DecisionEvidenceScope) -> tuple[str, tuple[str, ...]] | None:
    if item.decision not in JOB_DECISIONS:
        return "unknown_decision", ()
    if not item.reason.strip():
        return "empty_reason", ()
    invalid = tuple(ref for ref in item.evidence_refs if not scope.allows(ref))
    if invalid:
        return "unknown_evidence_refs", invalid
    if item.decision == "done":
        if not item.evidence_refs:
            return "done_missing_evidence", ()
        if not any(ref in scope.current_epoch_refs for ref in item.evidence_refs):
            return "done_missing_current_evidence", ()
    if item.decision == "continue" and not item.next_focus.strip():
        return "continue_missing_next_focus", ()
    return None


def parse_job_decision_detailed(
    text: str, evidence: DecisionEvidenceScope | Mapping[str, Any]
) -> JobDecision | DecisionRejection:
    """解析并校验继续决策；失败方保留机器可读的原因与有限回复摘录。"""
    scope = _decision_scope(evidence)
    raw_excerpt = clip(text or "", 500)

    def reject(code: str, invalid_refs: tuple[str, ...] = ()) -> DecisionRejection:
        return DecisionRejection(code=code, reply_excerpt=raw_excerpt, invalid_refs=invalid_refs)

    data = parse_json_object(text or "", prefer_keys=("decision", "reason"))
    if data is None:
        return reject("invalid_json")
    decision = data.get("decision")
    reason = data.get("reason")
    if not isinstance(decision, str) or not isinstance(reason, str):
        return reject("invalid_schema")
    raw_refs = data.get("evidence_refs", [])
    if raw_refs is None:
        raw_refs = []
    if not isinstance(raw_refs, list) or not all(isinstance(ref, str) for ref in raw_refs):
        return reject("invalid_schema")
    raw_next = data.get("next_focus", "")
    if raw_next is None:
        raw_next = ""
    if not isinstance(raw_next, str):
        return reject("invalid_schema")
    item = JobDecision(
        decision=decision.strip(),
        reason=clip(reason.strip(), 1_000),
        evidence_refs=tuple(ref.strip() for ref in raw_refs),
        next_focus=clip(raw_next.strip(), 500),
    )
    invalid = _validate_decision(item, scope)
    return item if invalid is None else reject(*invalid)


def parse_job_decision(text: str, evidence: DecisionEvidenceScope | Mapping[str, Any]) -> JobDecision | None:
    """兼容旧调用方的二值入口；JobRunner 用 detailed 版本记录拒绝原因。"""
    parsed = parse_job_decision_detailed(text, evidence)
    return parsed if isinstance(parsed, JobDecision) else None


def decision_is_valid(item: JobDecision, evidence: DecisionEvidenceScope | Mapping[str, Any]) -> bool:
    """所有引用必须在累计真实证据域；done 至少一条指向当前 Epoch 的新证据。"""
    return _validate_decision(item, _decision_scope(evidence)) is None


def _valid_evidence_refs(checkpoint: Mapping[str, Any]) -> set[str]:
    scope = DecisionEvidenceScope.from_checkpoints([checkpoint])
    return set(scope.cumulative_refs | scope.current_epoch_refs)
