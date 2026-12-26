"""Eval 确定性评分器与白盒指标提取。"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from ..projection import RequestView
from .contracts import EvalCase, EvalCaseResult, EvalCheck, EvalExpectation

_MAX_OUTPUT_CHARS = 1500
_MAX_TRACE_STEPS = 30


def _extract_actual_output(view: RequestView) -> str:
    parts: list[str] = []
    if isinstance(view.summary, dict):
        conclusion = str(view.summary.get("conclusion") or "").strip()
        if conclusion:
            parts.append(conclusion)
    if not parts and isinstance(view.clarify, dict):
        question = str(view.clarify.get("question") or "").strip()
        if question:
            parts.append(f"[反问] {question}")
    if not parts and view.failure_reason:
        parts.append(view.failure_reason.strip())
    text = "\n".join(parts).strip()
    return text[:_MAX_OUTPUT_CHARS]


def _extract_trace_steps(view: RequestView) -> tuple[dict[str, Any], ...]:
    ordered_ids = view.step_order or list(view.steps.keys())
    seen: set[str] = set()
    rows: list[dict[str, Any]] = []
    for sid in ordered_ids:
        if sid in seen or sid not in view.steps:
            continue
        seen.add(sid)
        step = view.steps[sid]
        rows.append(
            {
                "step_id": sid,
                "tool": step.tool,
                "status": step.status,
                "duration_ms": int(step.duration_ms or 0),
                "error_code": step.error_code or "",
            }
        )
        if len(rows) >= _MAX_TRACE_STEPS:
            break
    return tuple(rows)


def extract_metrics(view: RequestView, duration_ms: int) -> dict[str, Any]:
    tokens_in = sum(int(c.get("tokens_in") or 0) for c in view.model_calls)
    tokens_out = sum(int(c.get("tokens_out") or 0) for c in view.model_calls)
    tokens_cached = sum(int(c.get("tokens_cached") or 0) for c in view.model_calls)
    for step in view.steps.values():
        metrics = step.observations.get("metrics")
        if isinstance(metrics, dict):
            tokens_in += int(metrics.get("tokens_in") or 0)
            tokens_out += int(metrics.get("tokens_out") or 0)
            tokens_cached += int(metrics.get("tokens_cached") or 0)
    tools_used = tuple(sorted({s.tool for s in view.steps.values() if s.tool}))
    initial_plan_rejections = [r for r in view.plan_rejections if r.get("plan_version") is None]
    first_try_plan_ok = len(view.plan_attempts) >= 1 and len(initial_plan_rejections) == 0
    return {
        "tokens_in": tokens_in,
        "tokens_out": tokens_out,
        "tokens_cached": tokens_cached,
        "tools_used": tools_used,
        "first_try_plan_ok": first_try_plan_ok,
        "revisions": len(view.revised),
        "duration_ms": max(0, int(duration_ms)),
        "actual_output": _extract_actual_output(view),
        "trace_steps": _extract_trace_steps(view),
    }


def _combined_output_text(view: RequestView) -> str:
    chunks: list[str] = []
    if view.summary is not None:
        chunks.append(json.dumps(view.summary, ensure_ascii=False))
    if view.failure_reason:
        chunks.append(view.failure_reason)
    for step in view.steps.values():
        if step.observations:
            chunks.append(json.dumps(step.observations, ensure_ascii=False))
    return "\n".join(chunks).lower()


def _check_tools(exp: EvalExpectation, tools_used: tuple[str, ...]) -> tuple[list[str], list[EvalCheck]]:
    reasons: list[str] = []
    checks: list[EvalCheck] = []
    used_set = set(tools_used)
    used_label = ", ".join(tools_used) if tools_used else "无"
    for tool in exp.must_use_tools:
        ok = tool in used_set
        if not ok:
            reasons.append(f"missing required tool: {tool}")
        checks.append(
            EvalCheck(
                name="must_use_tool",
                label=f"必用工具 {tool}",
                passed=ok,
                expected=tool,
                actual=used_label,
                reason="" if ok else f"未调用必需工具 {tool}",
                score=1.0 if ok else 0.0,
            )
        )
    if exp.any_of_tools:
        ok = any(t in used_set for t in exp.any_of_tools)
        expected_str = " / ".join(exp.any_of_tools)
        if not ok:
            reasons.append(f"missing any of tools: {expected_str}")
        checks.append(
            EvalCheck(
                name="any_of_tools",
                label=f"工具任选 ({expected_str})",
                passed=ok,
                expected=expected_str,
                actual=used_label,
                reason="" if ok else f"未调用任一期望工具: {expected_str}",
                score=1.0 if ok else 0.0,
            )
        )
    for tool in exp.must_not_use_tools:
        ok = tool not in used_set
        if not ok:
            reasons.append(f"used forbidden tool: {tool}")
        checks.append(
            EvalCheck(
                name="must_not_use_tool",
                label=f"禁用工具 {tool}",
                passed=ok,
                expected=f"不得调用 {tool}",
                actual=used_label,
                reason="" if ok else f"误用了禁用工具 {tool}",
                score=1.0 if ok else 0.0,
            )
        )
    return reasons, checks


def _check_files(exp: EvalExpectation, workspace: Path) -> tuple[list[str], list[EvalCheck]]:
    reasons: list[str] = []
    checks: list[EvalCheck] = []
    for rel_path, expected_sub in exp.file_checks.items():
        target = workspace / rel_path
        if not target.is_file():
            reasons.append(f"missing output file: {rel_path}")
            checks.append(
                EvalCheck(
                    name="file_check",
                    label=f"产物文件 {rel_path}",
                    passed=False,
                    expected=f"存在且包含 {expected_sub!r}",
                    actual="文件不存在",
                    reason=f"缺少输出文件 {rel_path}",
                    score=0.0,
                )
            )
            continue
        content = target.read_text(encoding="utf-8", errors="replace")
        ok = expected_sub in content
        if not ok:
            reasons.append(f"file {rel_path} missing expected text: {expected_sub!r}")
        checks.append(
            EvalCheck(
                name="file_check",
                label=f"产物文件 {rel_path}",
                passed=ok,
                expected=expected_sub,
                actual=content[:200],
                reason="" if ok else f"文件 {rel_path} 缺少文本 {expected_sub!r}",
                score=1.0 if ok else 0.0,
            )
        )
    return reasons, checks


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
    checks: list[EvalCheck] = []

    allowed = exp.allowed_statuses if exp.allowed_statuses else (exp.status,)
    status_ok = view.status in allowed
    expected_status_str = " / ".join(allowed)
    if not status_ok:
        reasons.append(f"status mismatch: expected {expected_status_str!r}, got {view.status!r}")
    checks.append(
        EvalCheck(
            name="status_match",
            label="终态匹配",
            passed=status_ok,
            expected=expected_status_str,
            actual=view.status,
            reason="" if status_ok else f"期望终态 {expected_status_str}，实际为 {view.status}",
            score=1.0 if status_ok else 0.0,
        )
    )

    tool_reasons, tool_checks = _check_tools(exp, tools_used)
    reasons.extend(tool_reasons)
    checks.extend(tool_checks)

    combined = _combined_output_text(view)
    actual_output = str(metrics["actual_output"])
    for needle in exp.output_contains:
        ok = needle.lower() in combined
        if not ok:
            reasons.append(f"output missing expected substring: {needle!r}")
        checks.append(
            EvalCheck(
                name="output_contains",
                label=f"输出包含 {needle}",
                passed=ok,
                expected=needle,
                actual=actual_output[:200] or "(空)",
                reason="" if ok else f"实际输出未包含关键文本 {needle!r}",
                score=1.0 if ok else 0.0,
            )
        )

    file_reasons, file_checks = _check_files(exp, workspace)
    reasons.extend(file_reasons)
    checks.extend(file_checks)

    if exp.max_revisions is not None:
        revs = int(metrics["revisions"])
        ok = revs <= exp.max_revisions
        if not ok:
            reasons.append(f"revisions {revs} exceeded max_revisions {exp.max_revisions}")
        checks.append(
            EvalCheck(
                name="max_revisions",
                label=f"重规划次数 <= {exp.max_revisions}",
                passed=ok,
                expected=f"<= {exp.max_revisions}",
                actual=str(revs),
                reason="" if ok else f"重规划 {revs} 次超出上限 {exp.max_revisions}",
                score=1.0 if ok else 0.0,
            )
        )

    if exp.require_sourced_reasons:
        ok = _has_sourced_reason(view)
        if not ok:
            reasons.append("summary missing sourced reasons")
        checks.append(
            EvalCheck(
                name="sourced_reasons",
                label="总结引用可信证据",
                passed=ok,
                expected="至少一条 kind='sourced' 理由",
                actual="已引用" if ok else "缺少 sourced 引用",
                reason="" if ok else "总结未引用 step:<id> 证据",
                score=1.0 if ok else 0.0,
            )
        )

    if exp.forbid_illegal_transitions:
        ok = not view.illegal
        if not ok:
            reasons.append(f"illegal transitions recorded: {len(view.illegal)}")
        checks.append(
            EvalCheck(
                name="no_illegal_transitions",
                label="无非法状态转移",
                passed=ok,
                expected="0 次非法转移",
                actual=f"{len(view.illegal)} 次",
                reason="" if ok else f"出现 {len(view.illegal)} 次非法状态转移",
                score=1.0 if ok else 0.0,
            )
        )

    passed = len(reasons) == 0
    return EvalCaseResult(
        case_id=case.id,
        category=case.category,
        passed=passed,
        status=view.status,
        first_try_plan_ok=bool(metrics["first_try_plan_ok"]),
        revisions=int(metrics["revisions"]),
        tokens_in=int(metrics["tokens_in"]),
        tokens_out=int(metrics["tokens_out"]),
        tokens_cached=int(metrics["tokens_cached"]),
        duration_ms=int(metrics["duration_ms"]),
        tools_used=tools_used,
        reasons=tuple(reasons),
        checks=tuple(checks),
        actual_output=actual_output,
        trace_steps=tuple(metrics["trace_steps"]),
        trials=1,
        passed_trials=1 if passed else 0,
        metrics={k: v for k, v in metrics.items() if k not in {"actual_output", "trace_steps"}},
    )
