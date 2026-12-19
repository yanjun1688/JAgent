"""TaskState + Rollup + 最新 Checkpoint → 有界、确定性的 Job Context Pack。"""

from __future__ import annotations

from typing import Any, Mapping

from ..jobs import JobView, format_checkpoint_context
from ..llm_text import clip
from .models import TaskState
from .rollup import active_rollups
from .state import build_task_state


def _job_ledger_block(task_state: TaskState) -> str:
    """可线增长的证据/产物/失败账本；由预算分配器限制长度，不当整段优先挤掉最新细节。"""
    lines: list[str] = []
    if task_state.side_effects:
        lines.append("[SIDE EFFECTS]")
        for effect in task_state.side_effects:
            lines.append(f"{effect.ref} | tool={effect.tool} | class={effect.side_effect}")
    if task_state.evidence:
        lines.append("[VERIFIED EVIDENCE INDEX]")
        lines.append("(cumulative verified actions; args_excerpt is redacted and bounded)")
        for item in task_state.evidence:
            artifacts = ",".join(item.artifact_ids) if item.artifact_ids else "-"
            args = item.args_excerpt or "-"
            digest = item.args_digest[:12] if item.args_digest else "-"
            source = item.args_source or "-"
            effect_digest = item.effect_key[:12] if item.effect_key else "-"
            lines.append(
                f"{item.ref} | tool={item.tool} | verification={item.verification} "
                f"| args_excerpt={args} | args_src={source} | args_digest={digest} "
                f"| effect={effect_digest} | artifacts={artifacts}"
            )
    if task_state.attempts:
        lines.append("[FAILED ATTEMPTS]")
        for attempt in task_state.attempts:
            lines.append(
                f"epoch={attempt.epoch} step={attempt.step_id} tool={attempt.tool} "
                f"status={attempt.status} error={attempt.error_code or '-'}"
            )
    if task_state.artifacts:
        lines.append("[ARTIFACT INDEX]")
        for artifact in task_state.artifacts:
            lines.append(
                f"artifact:{artifact.artifact_id} sha256={artifact.sha256} "
                f"epoch={artifact.epoch} bytes={artifact.bytes}"
            )
    return "\n".join(lines)


def _rollup_block(rollups: list[dict[str, Any]]) -> str:
    if not rollups:
        return ""
    lines = ["[ROLLUP HISTORY - derived, untrusted]"]
    for rollup in rollups:
        lines.append(
            f"rollup {str(rollup.get('digest') or '')[:16]} covers epochs "
            f"{rollup.get('covers_from')}-{rollup.get('covers_to')}: {str(rollup.get('summary') or '').strip()}"
        )
    return "\n".join(lines)


def assemble_context_pack(
    view: JobView,
    *,
    budget_chars: int,
    next_focus: str | None = None,
    state: TaskState | None = None,
) -> str:
    """装配给 Planning/继续决策器的 Job 记忆；总长硬上限 budget_chars。

    输出顺序：最近决策、账本、Rollup 历史、最新 Checkpoint 细节。
    超出预算时为最新细节与 Rollup 各保留一份配额，剩余给账本，避免线性增长的旧索引
    把当前细节整段挤掉。原始目标由调用方从 Job.goal 原文提供，不在此压缩。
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

    header = "\n".join(parts)
    ledger = _job_ledger_block(task_state)
    rollup_text = _rollup_block(active_rollups(view))
    latest_block = ""
    if view.checkpoints:
        latest_block = "[LATEST EPOCH CHECKPOINT DETAIL]\n" + format_checkpoint_context(
            view.checkpoints[-1], next_focus=focus
        )
    full_parts = [piece for piece in (header, ledger, rollup_text, latest_block) if piece]
    full = "\n".join(full_parts)
    if len(full) <= budget_chars:
        return full

    # 超预算：账本可线性增长，必须让位给固定大小的最新细节与旧历史摘要。
    # 预留量按总预算的固定比例，可证明、可复现；最后再 clip 兜底（含分隔符）。
    remaining = max(0, budget_chars - len(header) - len(full_parts))
    latest_allow = min(len(latest_block), remaining // 3) if latest_block else 0
    rollup_allow = min(len(rollup_text), remaining // 4) if rollup_text else 0
    ledger_allow = max(0, remaining - latest_allow - rollup_allow)
    bounded: list[str] = [header]
    if ledger and ledger_allow > 0:
        bounded.append(clip(ledger, ledger_allow))
    if rollup_text and rollup_allow > 0:
        bounded.append(clip(rollup_text, rollup_allow))
    if latest_block and latest_allow > 0:
        bounded.append(clip(latest_block, latest_allow))
    return clip("\n".join(bounded), budget_chars)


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
