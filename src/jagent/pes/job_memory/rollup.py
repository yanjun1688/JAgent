"""旧叶子 Checkpoint → 确定性 Rollup Checkpoint（有损派生视图，不删原始事实）。"""

from __future__ import annotations

from typing import Any

from ..contracts import digest_of
from ..jobs import JobView
from ..llm_text import clip
from .state import evidence_ref

#: 一条 Rollup 摘要的字符上限（防止单个压缩节点自己膨胀）。
ROLLUP_SUMMARY_CHARS = 4_000


def unrolled_checkpoints(view: JobView) -> list[dict[str, Any]]:
    """尚未被任何 Rollup 的 source_digests 覆盖的叶子 Checkpoint。"""
    covered = {digest for rollup in view.rollups for digest in (rollup.get("source_digests") or ())}
    return [checkpoint for checkpoint in view.checkpoints if checkpoint.get("digest") not in covered]


def rollup_candidates(view: JobView, *, after_epochs: int) -> list[dict[str, Any]]:
    """触发规则：未压缩叶子数 > after_epochs 时，把除最新一个外的未压缩叶子压缩。"""
    if after_epochs < 1:
        raise ValueError("after_epochs must be >= 1")
    pending = unrolled_checkpoints(view)
    if len(pending) <= after_epochs:
        return []
    return pending[:-1]


def build_rollup(view: JobView, checkpoints: list[dict[str, Any]]) -> dict[str, Any]:
    """从指定旧叶子 Checkpoint 生成确定性 Rollup；不调模型、不改旧 Checkpoint。"""
    if not checkpoints:
        raise ValueError("rollup requires at least one source checkpoint")
    source_digests = [str(cp.get("digest") or "") for cp in checkpoints]
    if any(not digest for digest in source_digests):
        raise ValueError("every rollup source checkpoint needs a digest")
    epochs = [int(cp.get("epoch") or 0) for cp in checkpoints]
    if epochs != sorted(epochs) or any(e < 1 for e in epochs):
        raise ValueError("rollup source epochs must be positive and ordered")
    decision_by_epoch = {e.epoch: e for e in view.epochs}
    lines: list[str] = []
    citations: list[str] = []
    for cp in checkpoints:
        epoch = int(cp.get("epoch") or 0)
        summary = cp.get("summary") if isinstance(cp.get("summary"), dict) else {}
        conclusion = str((summary or {}).get("conclusion") or "").strip()
        lines.append(f"Epoch {epoch}：{clip(conclusion, 500)}")
        passed: list[str] = []
        raw_steps = cp.get("steps")
        if isinstance(raw_steps, list):
            passed = [str(s.get("id")) for s in raw_steps if isinstance(s, dict) and s.get("id")]
        if passed:
            lines.append("  通过步骤：" + ", ".join(passed))
            citations.extend(evidence_ref(epoch, step_id) for step_id in passed)
        raw_artifacts = cp.get("artifacts")
        if isinstance(raw_artifacts, list):
            for artifact in raw_artifacts:
                if isinstance(artifact, dict) and artifact.get("artifact_id"):
                    citations.append(f"artifact:{artifact['artifact_id']}")
        decision = decision_by_epoch.get(epoch)
        if decision is not None and decision.decision:
            lines.append(
                f"  决策：{decision.decision} · {clip(decision.reason, 300)}"
                + (f" · next_focus: {clip(decision.next_focus, 300)}" if decision.next_focus else "")
            )
    body = {
        "level": 1,
        "covers_from": epochs[0],
        "covers_to": epochs[-1],
        "source_digests": source_digests,
        "prior_rollup_digest": str(view.rollups[-1].get("digest") or "") if view.rollups else "",
        "summary": clip("\n".join(lines), ROLLUP_SUMMARY_CHARS),
        "citations": list(dict.fromkeys(citations)),
        "generated_by": "template",
    }
    return {**body, "digest": digest_of(body)}


def validate_rollup(rollup: dict[str, Any], view: JobView) -> bool:  # noqa: C901 - 逐层拒绝非法摘要/覆盖
    """确定性校验：digest、源 digest、连续 epoch 覆盖、引用都必须成立。"""
    body = {key: value for key, value in rollup.items() if key != "digest"}
    if not isinstance(rollup.get("digest"), str) or rollup["digest"] != digest_of(body):
        return False
    if rollup.get("level") != 1 or rollup.get("generated_by") != "template":
        return False
    try:
        covers_from = int(rollup.get("covers_from") or 0)
        covers_to = int(rollup.get("covers_to") or 0)
    except (TypeError, ValueError):
        return False
    if covers_from < 1 or covers_to < covers_from:
        return False
    sources = rollup.get("source_digests")
    if not isinstance(sources, list) or not sources or not all(isinstance(s, str) for s in sources):
        return False
    by_digest = {str(cp.get("digest")): cp for cp in view.checkpoints if cp.get("digest")}
    expected = [cp for cp in view.checkpoints if covers_from <= int(cp.get("epoch") or 0) <= covers_to]
    if [str(cp.get("digest")) for cp in expected] != sources:
        return False
    if any(digest not in by_digest for digest in sources):
        return False
    # prior 链必须指向紧邻的上一枚 Rollup（新 Rollup 指向 view 末尾；已有 Rollup 指向其前驱）。
    rollup_digests = [str(r.get("digest") or "") for r in view.rollups]
    if rollup.get("digest") in rollup_digests:
        position = rollup_digests.index(str(rollup["digest"]))
        expected_prior = rollup_digests[position - 1] if position > 0 else ""
    else:
        expected_prior = rollup_digests[-1] if rollup_digests else ""
    if str(rollup.get("prior_rollup_digest") or "") != expected_prior:
        return False
    # 已被其他 Rollup 覆盖的源不可重复压缩（prior 链之外不允许重复）。
    previous_cover = {
        d for r in view.rollups if r.get("digest") != rollup.get("digest") for d in r.get("source_digests") or ()
    }
    if any(digest in previous_cover for digest in sources):
        return False
    citations = rollup.get("citations")
    if not isinstance(citations, list) or not all(isinstance(c, str) for c in citations):
        return False
    valid_refs: set[str] = set()
    for cp in expected:
        epoch = int(cp.get("epoch") or 0)
        for step in cp.get("steps") or ():
            if isinstance(step, dict) and step.get("id"):
                valid_refs.add(evidence_ref(epoch, str(step["id"])))
        for artifact in cp.get("artifacts") or ():
            if isinstance(artifact, dict) and artifact.get("artifact_id"):
                valid_refs.add(f"artifact:{artifact['artifact_id']}")
    return all(ref in valid_refs for ref in citations)
