"""E5 宏观多轮：Job/Epoch/Checkpoint 的纯数据模型与只读投影。

本模块不调模型、不写事件。Job 是外层宏观任务；Epoch 是一次普通 PES Run。
Job 事件只带 job_id，不带 run_id，因此不会进入 RequestView 的 Run 状态机。
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any, Mapping, Sequence

from .contracts import Event, EventType, digest_of, payload_job_id
from .llm_text import clip, dump, parse_json_object
from .projection import frozen_from_payload, project

JOB_OUTCOMES: frozenset[str] = frozenset({"completed", "blocked", "failed", "cancelled"})
JOB_DECISIONS: frozenset[str] = frozenset({"done", "continue", "blocked"})

#: 单个步骤的观测摘录上限（Checkpoint 只留证据摘要，全文留在事件/产物库）。
CHECKPOINT_OBSERVATION_CHARS = 600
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

    steps: list[dict[str, Any]] = []
    capability_by_tool = _capability_by_tool(run_events)
    for step_id in view.step_order:
        step = view.steps[step_id]
        if step.status != "passed":
            continue
        capability = capability_by_tool.get(step.tool)
        steps.append(
            {
                "id": step_id,
                "tool": step.tool,
                "status": step.status,
                "verification": step.verification,
                "artifact_ids": list(step.artifacts),
                "observations_excerpt": clip(dump(step.observations), CHECKPOINT_OBSERVATION_CHARS),
                "capability": capability.name if capability is not None else "",
                "side_effect": capability.side_effect if capability is not None else "unknown",
            }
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
        },
        "steps": steps,
        "attempts": attempts,
        "artifacts": [dict(artifact) for artifact in view.artifacts],
        "prior_digest": prior_digest,
    }
    return {**body, "digest": digest_of(body)}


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
            if excerpt:
                lines.append(f"observation_excerpt: {clip(excerpt, 800)}")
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


def parse_job_decision(text: str, checkpoint: Mapping[str, Any]) -> JobDecision | None:
    """解析并确定性校验继续决策器的 JSON；非法/无有效依据的 done 返回 None。"""
    data = parse_json_object(text or "", prefer_keys=("decision", "reason"))
    if data is None:
        return None
    decision = data.get("decision")
    reason = data.get("reason")
    if not isinstance(decision, str) or not isinstance(reason, str) or not reason.strip():
        return None
    raw_refs = data.get("evidence_refs", [])
    if raw_refs is None:
        raw_refs = []
    if not isinstance(raw_refs, list) or not all(isinstance(ref, str) for ref in raw_refs):
        return None
    raw_next = data.get("next_focus", "")
    if raw_next is None:
        raw_next = ""
    if not isinstance(raw_next, str):
        return None
    item = JobDecision(
        decision=decision.strip(),
        reason=clip(reason.strip(), 1_000),
        evidence_refs=tuple(ref.strip() for ref in raw_refs),
        next_focus=clip(raw_next.strip(), 500),
    )
    return item if decision_is_valid(item, checkpoint) else None


def decision_is_valid(item: JobDecision, checkpoint: Mapping[str, Any]) -> bool:
    """done 至少引用一条当前 Checkpoint 的真实证据；continue 必须有 next_focus。"""
    if item.decision not in JOB_DECISIONS or not item.reason.strip():
        return False
    valid_refs = _valid_evidence_refs(checkpoint)
    if any(ref not in valid_refs for ref in item.evidence_refs):
        return False
    if item.decision == "done":
        return bool(item.evidence_refs)
    if item.decision == "continue":
        return bool(item.next_focus.strip())
    return True


def _valid_evidence_refs(checkpoint: Mapping[str, Any]) -> set[str]:
    valid: set[str] = set()
    epoch = int(checkpoint.get("epoch") or 0)
    raw_steps = checkpoint.get("steps")
    if isinstance(raw_steps, list):
        for raw in raw_steps:
            if isinstance(raw, Mapping) and raw.get("status") == "passed" and raw.get("id"):
                valid.add(f"step:{raw['id']}")
                if epoch:
                    valid.add(f"epoch:{epoch}/step:{raw['id']}")
    raw_artifacts = checkpoint.get("artifacts")
    if isinstance(raw_artifacts, list):
        for raw in raw_artifacts:
            if isinstance(raw, Mapping) and raw.get("artifact_id"):
                valid.add(f"artifact:{raw['artifact_id']}")
    return valid
