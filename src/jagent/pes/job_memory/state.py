"""JobView → TaskState 的确定性只读投影。"""

from __future__ import annotations

from typing import Mapping

from ..jobs import JobView
from .models import (
    ArtifactRecord,
    AttemptRecord,
    DecisionRecord,
    EvidenceRecord,
    SideEffectRecord,
    TaskState,
)


def evidence_ref(epoch: int, step_id: str) -> str:
    """跨 Epoch 唯一的步骤引用；裸 step:t1 只在单个 Checkpoint 内有效。"""
    return f"epoch:{epoch}/step:{step_id}"


def build_task_state(view: JobView) -> TaskState:  # noqa: C901 - 多类账本聚合，保持单一遍历
    """从 JobView 的所有 Checkpoint / 决策确定性重算 Job 级工作态。零模型。"""
    state = TaskState(
        job_id=view.job_id,
        epoch_cursor=view.epochs_used,
        rollup_digests=[
            str(r.get("digest") or "")
            for r in view.rollups
            if r.get("digest")
            and str(r["digest"]) not in {d for other in view.rollups for d in (other.get("source_digests") or ())}
        ],
    )
    seen_artifacts: set[str] = set()
    for checkpoint in view.checkpoints:
        epoch = int(checkpoint.get("epoch") or 0)
        digest = str(checkpoint.get("digest") or "")
        if digest:
            state.last_checkpoint_digest = digest
        raw_steps = checkpoint.get("steps")
        if isinstance(raw_steps, list):
            for raw in raw_steps:
                if not isinstance(raw, Mapping) or not raw.get("id"):
                    continue
                step_id = str(raw["id"])
                side_effect = str(raw.get("side_effect") or "unknown")
                artifact_ids = tuple(str(a) for a in (raw.get("artifact_ids") or ()))
                record = EvidenceRecord(
                    ref=evidence_ref(epoch, step_id),
                    epoch=epoch,
                    step_id=step_id,
                    tool=str(raw.get("tool") or ""),
                    verification=str(raw.get("verification") or ""),
                    artifact_ids=artifact_ids,
                    side_effect=side_effect,
                    args_digest=str(raw.get("args_digest") or ""),
                    args_excerpt=str(raw.get("args_excerpt") or ""),
                    args_source=str(raw.get("args_source") or ""),
                    effect_key=str(raw.get("effect_key") or ""),
                )
                state.evidence.append(record)
                if side_effect not in ("", "none", "unknown"):
                    state.side_effects.append(
                        SideEffectRecord(
                            ref=record.ref,
                            epoch=epoch,
                            tool=record.tool,
                            side_effect=side_effect,
                            artifact_ids=artifact_ids,
                        )
                    )
        raw_attempts = checkpoint.get("attempts")
        if isinstance(raw_attempts, list):
            for raw in raw_attempts:
                if isinstance(raw, Mapping):
                    state.attempts.append(
                        AttemptRecord(
                            epoch=epoch,
                            step_id=str(raw.get("step_id") or ""),
                            tool=str(raw.get("tool") or ""),
                            status=str(raw.get("status") or ""),
                            error_code=str(raw.get("error_code") or ""),
                        )
                    )
        raw_artifacts = checkpoint.get("artifacts")
        if isinstance(raw_artifacts, list):
            for raw in raw_artifacts:
                if not isinstance(raw, Mapping):
                    continue
                artifact_id = str(raw.get("artifact_id") or "")
                if not artifact_id or artifact_id in seen_artifacts:
                    continue
                seen_artifacts.add(artifact_id)
                state.artifacts.append(
                    ArtifactRecord(
                        artifact_id=artifact_id,
                        sha256=str(raw.get("sha256") or ""),
                        epoch=epoch,
                        mime=str(raw.get("mime") or ""),
                        bytes=int(raw.get("bytes") or 0),
                    )
                )
    for epoch_view in view.epochs:
        if epoch_view.decision or epoch_view.reason or epoch_view.next_focus:
            state.decisions.append(
                DecisionRecord(
                    epoch=epoch_view.epoch,
                    decision=epoch_view.decision,
                    reason=epoch_view.reason,
                    evidence_refs=tuple(epoch_view.evidence_refs),
                    next_focus=epoch_view.next_focus,
                )
            )
    return state
