"""Eval 确定性评分器与白盒指标提取。"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from ..projection import RequestView
from .contracts import EvalCase, EvalCaseResult, EvalExpectation


def extract_metrics(view: RequestView, duration_ms: int) -> dict[str, Any]:
    tokens_in = sum(int(c.get("tokens_in") or 0) for c in view.model_calls)
    tokens_out = sum(int(c.get("tokens_out") or 0) for c in view.model_calls)
    for step in view.steps.values():
        metrics = step.observations.get("metrics")
        if isinstance(metrics, dict):
            tokens_in += int(metrics.get("tokens_in") or 0)
            tokens_out += int(metrics.get("tokens_out") or 0)
    tools_used = tuple(sorted({s.tool for s in view.steps.values() if s.tool}))
    initial_plan_rejections = [r for r in view.plan_rejections if r.get("plan_version") is None]
    first_try_plan_ok = len(view.plan_attempts) >= 1 and len(initial_plan_rejections) == 0
    return {
        "tokens_in": tokens_in,
        "tokens_out": tokens_out,
        "tools_used": tools_used,
        "first_try_plan_ok": first_try_plan_ok,
        "revisions": len(view.revised),
        "duration_ms": max(0, int(duration_ms)),
    }


def _combined_output_text(view: RequestView) -> str:
    chunks: list[str] = []
    if view.summary is not None:
        chunks.append(json.dumps(view.summary, ensure_ascii=False))
    for step in view.steps.values():
        if step.observations:
            chunks.append(json.dumps(step.observations, ensure_ascii=False))
    return "\n".join(chunks).lower()


def _check_tools(exp: EvalExpectation, tools_used: tuple[str, ...]) -> list[str]:
    reasons: list[str] = []
    used_set = set(tools_used)
    for tool in exp.must_use_tools:
        if tool not in used_set:
            reasons.append(f"missing required tool: {tool}")
    for tool in exp.must_not_use_tools:
        if tool in used_set:
            reasons.append(f"used forbidden tool: {tool}")
    return reasons


def _check_files(exp: EvalExpectation, workspace: Path) -> list[str]:
    reasons: list[str] = []
    for rel_path, expected_sub in exp.file_checks.items():
        target = workspace / rel_path
        if not target.is_file():
            reasons.append(f"missing output file: {rel_path}")
            continue
        content = target.read_text(encoding="utf-8", errors="replace")
        if expected_sub not in content:
            reasons.append(f"file {rel_path} missing expected text: {expected_sub!r}")
    return reasons


def _has_sourced_reason(view: RequestView) -> bool:
    if not isinstance(view.summary, dict):
        return False
    raw_reasons = view.summary.get("reasons")
    if not isinstance(raw_reasons, list):
        return False
    return any(isinstance(r, dict) and r.get("kind") == "sourced" for r in raw_reasons)


def grade_case(case: EvalCase, view: RequestView, workspace: Path, duration_ms: int) -> EvalCaseResult:
    exp = case.expected
    metrics = extract_metrics(view, duration_ms)
    tools_used: tuple[str, ...] = metrics["tools_used"]
    reasons: list[str] = []

    if view.status != exp.status:
        reasons.append(f"status mismatch: expected {exp.status!r}, got {view.status!r}")
    reasons.extend(_check_tools(exp, tools_used))

    combined = _combined_output_text(view)
    for needle in exp.output_contains:
        if needle.lower() not in combined:
            reasons.append(f"output missing expected substring: {needle!r}")

    reasons.extend(_check_files(exp, workspace))
    if exp.max_revisions is not None and metrics["revisions"] > exp.max_revisions:
        reasons.append(f"revisions {metrics['revisions']} exceeded max_revisions {exp.max_revisions}")
    if exp.require_sourced_reasons and not _has_sourced_reason(view):
        reasons.append("summary missing sourced reasons")
    if exp.forbid_illegal_transitions and view.illegal:
        reasons.append(f"illegal transitions recorded: {len(view.illegal)}")

    return EvalCaseResult(
        case_id=case.id,
        category=case.category,
        passed=len(reasons) == 0,
        status=view.status,
        first_try_plan_ok=bool(metrics["first_try_plan_ok"]),
        revisions=int(metrics["revisions"]),
        tokens_in=int(metrics["tokens_in"]),
        tokens_out=int(metrics["tokens_out"]),
        duration_ms=int(metrics["duration_ms"]),
        tools_used=tools_used,
        reasons=tuple(reasons),
        metrics=dict(metrics),
    )
