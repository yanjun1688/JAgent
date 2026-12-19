"""TaskState + Rollup + 最新 Checkpoint → 有界、确定性的 Job Context Pack。"""

from __future__ import annotations

from typing import Mapping

from ..jobs import JobView, format_checkpoint_context
from ..llm_text import clip
from .models import TaskState
from .state import build_task_state


def assemble_context_pack(  # noqa: C901 - 按优先级组装多段有界上下文，集中读更清楚
    view: JobView,
    *,
    budget_chars: int,
    next_focus: str | None = None,
    state: TaskState | None = None,
) -> str:
    """装配给 Planning/继续决策器的 Job 记忆；总长硬上限 budget_chars。

    顺序按重要性：目标之外的已确认证据、副作用、决策/未决、Rollup、最新 Checkpoint 细节。
    原始目标由调用方从 Job.goal 原文提供，不在此压缩。
    """
    if budget_chars < 1:
        raise ValueError("budget_chars must be >= 1")
    task_state = state if state is not None else build_task_state(view)
    parts: list[str] = [
        f"[JOB MEMORY] job_id={view.job_id} epochs_done={task_state.epoch_cursor} "
        f"last_checkpoint={task_state.last_checkpoint_digest[:16]}"
    ]
    latest = view.epochs[-1] if view.epochs else None
    focus = next_focus
    if focus is None:
        focus = latest.next_focus if latest is not None else ""
    if latest is not None and (latest.decision or latest.evidence_refs or focus):
        parts.append("[LAST DECISION]")
        parts.append(f"epoch={latest.epoch} decision={latest.decision or '-'} reason={clip(latest.reason, 500)}")
        if latest.evidence_refs:
            parts.append("evidence_refs=" + ", ".join(latest.evidence_refs))
        if focus:
            parts.append(f"next_focus(untrusted hint)={clip(focus, 500)}")

    if task_state.side_effects:
        parts.append("[SIDE EFFECTS]")
        for effect in task_state.side_effects:
            parts.append(f"{effect.ref} | tool={effect.tool} | class={effect.side_effect}")

    if task_state.evidence:
        parts.append("[VERIFIED EVIDENCE INDEX]")
        for item in task_state.evidence:
            artifacts = ",".join(item.artifact_ids) if item.artifact_ids else "-"
            parts.append(f"{item.ref} | tool={item.tool} | verification={item.verification} | artifacts={artifacts}")

    if task_state.attempts:
        parts.append("[FAILED ATTEMPTS]")
        for attempt in task_state.attempts:
            parts.append(
                f"epoch={attempt.epoch} step={attempt.step_id} tool={attempt.tool} "
                f"status={attempt.status} error={attempt.error_code or '-'}"
            )

    if task_state.artifacts:
        parts.append("[ARTIFACT INDEX]")
        for artifact in task_state.artifacts:
            parts.append(
                f"artifact:{artifact.artifact_id} sha256={artifact.sha256} "
                f"epoch={artifact.epoch} bytes={artifact.bytes}"
            )

    if view.rollups:
        parts.append("[ROLLUP HISTORY - derived, untrusted]")
        for rollup in view.rollups:
            parts.append(
                f"rollup {str(rollup.get('digest') or '')[:16]} covers epochs "
                f"{rollup.get('covers_from')}-{rollup.get('covers_to')}: {str(rollup.get('summary') or '').strip()}"
            )

    if view.checkpoints:
        latest_detail = format_checkpoint_context(view.checkpoints[-1], next_focus=focus)
        parts.append("[LATEST EPOCH CHECKPOINT DETAIL]")
        parts.append(latest_detail)

    text = "\n".join(parts)
    return clip(text, budget_chars)


def retrieve_evidence(view: JobView, ref: str, *, max_chars: int = 800) -> str | None:
    """按 epoch 限定的 step 引用或 artifact id 回查旧证据摘录；找不到返回 None。"""
    if max_chars < 1:
        raise ValueError("max_chars must be >= 1")
    if ref.startswith("epoch:") and "/step:" in ref:
        prefix, step_id = ref.split("/step:", 1)
        try:
            epoch = int(prefix.removeprefix("epoch:"))
        except ValueError:
            return None
        for checkpoint in view.checkpoints:
            if int(checkpoint.get("epoch") or 0) != epoch:
                continue
            for step in checkpoint.get("steps") or ():
                if isinstance(step, Mapping) and str(step.get("id") or "") == step_id:
                    return clip(str(step.get("observations_excerpt") or ""), max_chars)
        return None
    if ref.startswith("artifact:"):
        artifact_id = ref.removeprefix("artifact:")
        for checkpoint in view.checkpoints:
            for artifact in checkpoint.get("artifacts") or ():
                if isinstance(artifact, Mapping) and str(artifact.get("artifact_id") or "") == artifact_id:
                    text = (
                        f"artifact:{artifact_id} sha256={artifact.get('sha256', '')} "
                        f"mime={artifact.get('mime', '')} bytes={artifact.get('bytes', '')} "
                        f"epoch={checkpoint.get('epoch', '')}"
                    )
                    return clip(text, max_chars)
        return None
    return None
