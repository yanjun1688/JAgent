"""Eval 数据契约、用例加载与报告对比。"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

ALLOWED_CATEGORIES: tuple[str, ...] = ("flow", "explore", "code_runner", "hybrid", "safety", "mcp")
ALLOWED_APPROVAL_MODES: tuple[str, ...] = ("auto_approve", "expect_waiting_human")
ALLOWED_STATUSES: tuple[str, ...] = ("completed", "waiting_human", "failed", "cancelled", "needs_input")
ALLOWED_GRADER_TYPES: tuple[str, ...] = ("code", "model", "human")
ALLOWED_CASE_SOURCES: tuple[str, ...] = ("manual", "promoted_from_run", "promoted_from_job")


def _require_str(value: object, name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{name} must be a non-empty string")
    return value


def _str_tuple(raw: object, name: str) -> tuple[str, ...]:
    if raw is None:
        return ()
    if isinstance(raw, str) or not isinstance(raw, (list, tuple)):
        raise ValueError(f"{name} must be a list of strings")
    out: list[str] = []
    for item in raw:
        if not isinstance(item, str):
            raise ValueError(f"{name} entries must be strings")
        out.append(item)
    return tuple(out)


def _str_dict(raw: object, name: str) -> dict[str, str]:
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise ValueError(f"{name} must be a JSON object")
    out: dict[str, str] = {}
    for key, val in raw.items():
        if not isinstance(key, str) or not isinstance(val, str):
            raise ValueError(f"{name} must map str -> str")
        out[key] = val
    return out


@dataclass(frozen=True)
class EvalCheck:
    """单条结构化断言结果（兼容 code / 未来 LLM-as-Judge / 人工评分）。"""

    name: str
    label: str
    passed: bool
    expected: str = ""
    actual: str = ""
    reason: str = ""
    grader_type: str = "code"
    score: float = 1.0

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "label": self.label,
            "passed": self.passed,
            "expected": self.expected,
            "actual": self.actual,
            "reason": self.reason,
            "grader_type": self.grader_type,
            "score": self.score,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> EvalCheck:
        gtype = str(data.get("grader_type") or "code")
        if gtype not in ALLOWED_GRADER_TYPES:
            gtype = "code"
        passed = bool(data.get("passed"))
        raw_score = data.get("score")
        score = float(raw_score) if isinstance(raw_score, (int, float)) else (1.0 if passed else 0.0)
        return cls(
            name=str(data.get("name") or ""),
            label=str(data.get("label") or data.get("name") or ""),
            passed=passed,
            expected=str(data.get("expected") or ""),
            actual=str(data.get("actual") or ""),
            reason=str(data.get("reason") or ""),
            grader_type=gtype,
            score=score,
        )


@dataclass(frozen=True)
class EvalExpectation:
    status: str = "completed"
    allowed_statuses: tuple[str, ...] = ()
    must_use_tools: tuple[str, ...] = ()
    any_of_tools: tuple[str, ...] = ()
    must_not_use_tools: tuple[str, ...] = ()
    output_contains: tuple[str, ...] = ()
    file_checks: dict[str, str] = field(default_factory=dict)
    max_revisions: int | None = None
    require_sourced_reasons: bool = False
    forbid_illegal_transitions: bool = True

    def validate(self) -> None:
        if self.status not in ALLOWED_STATUSES:
            raise ValueError(f"expected.status must be one of {ALLOWED_STATUSES}, got {self.status!r}")
        for st in _str_tuple(self.allowed_statuses, "allowed_statuses"):
            if st not in ALLOWED_STATUSES:
                raise ValueError(f"expected.allowed_statuses entry must be one of {ALLOWED_STATUSES}, got {st!r}")
        if self.max_revisions is not None and (isinstance(self.max_revisions, bool) or self.max_revisions < 0):
            raise ValueError(f"max_revisions must be >= 0, got {self.max_revisions!r}")
        _str_tuple(self.must_use_tools, "must_use_tools")
        _str_tuple(self.any_of_tools, "any_of_tools")
        _str_tuple(self.must_not_use_tools, "must_not_use_tools")
        _str_tuple(self.output_contains, "output_contains")
        _str_dict(self.file_checks, "file_checks")

    def to_dict(self) -> dict[str, Any]:
        self.validate()
        return {
            "status": self.status,
            "allowed_statuses": list(self.allowed_statuses),
            "must_use_tools": list(self.must_use_tools),
            "any_of_tools": list(self.any_of_tools),
            "must_not_use_tools": list(self.must_not_use_tools),
            "output_contains": list(self.output_contains),
            "file_checks": dict(self.file_checks),
            "max_revisions": self.max_revisions,
            "require_sourced_reasons": self.require_sourced_reasons,
            "forbid_illegal_transitions": self.forbid_illegal_transitions,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> EvalExpectation:
        if not isinstance(data, dict):
            raise ValueError("expected must be a JSON object")
        max_rev = data.get("max_revisions")
        if max_rev is not None and (isinstance(max_rev, bool) or not isinstance(max_rev, int)):
            raise ValueError("max_revisions must be an int or null")
        exp = cls(
            status=str(data.get("status") or "completed"),
            allowed_statuses=_str_tuple(data.get("allowed_statuses", ()), "allowed_statuses"),
            must_use_tools=_str_tuple(data.get("must_use_tools", ()), "must_use_tools"),
            any_of_tools=_str_tuple(data.get("any_of_tools", ()), "any_of_tools"),
            must_not_use_tools=_str_tuple(data.get("must_not_use_tools", ()), "must_not_use_tools"),
            output_contains=_str_tuple(data.get("output_contains", ()), "output_contains"),
            file_checks=_str_dict(data.get("file_checks", {}), "file_checks"),
            max_revisions=max_rev,
            require_sourced_reasons=bool(data.get("require_sourced_reasons", False)),
            forbid_illegal_transitions=bool(data.get("forbid_illegal_transitions", True)),
        )
        exp.validate()
        return exp


@dataclass(frozen=True)
class EvalCase:
    id: str
    category: str
    prompt: str
    tags: tuple[str, ...] = ()
    setup_files: dict[str, str] = field(default_factory=dict)
    approval_mode: str = "auto_approve"
    expected: EvalExpectation = field(default_factory=EvalExpectation)
    scripted_replies: tuple[dict[str, Any], ...] = ()
    #: 方案 C 预留：用例来源（manual / promoted_from_run / promoted_from_job）与来源 ID。
    source: str = "manual"
    source_id: str = ""

    def validate(self) -> None:
        _require_str(self.id, "id")
        _require_str(self.prompt, "prompt")
        if self.category not in ALLOWED_CATEGORIES:
            raise ValueError(f"category must be one of {ALLOWED_CATEGORIES}, got {self.category!r}")
        if self.approval_mode not in ALLOWED_APPROVAL_MODES:
            raise ValueError(f"approval_mode must be one of {ALLOWED_APPROVAL_MODES}, got {self.approval_mode!r}")
        if self.source not in ALLOWED_CASE_SOURCES:
            raise ValueError(f"source must be one of {ALLOWED_CASE_SOURCES}, got {self.source!r}")
        _str_tuple(self.tags, "tags")
        _str_dict(self.setup_files, "setup_files")
        self.expected.validate()

    def to_dict(self) -> dict[str, Any]:
        self.validate()
        out: dict[str, Any] = {
            "id": self.id,
            "category": self.category,
            "prompt": self.prompt,
            "tags": list(self.tags),
            "setup_files": dict(self.setup_files),
            "approval_mode": self.approval_mode,
            "expected": self.expected.to_dict(),
            "scripted_replies": [dict(r) for r in self.scripted_replies],
        }
        if self.source != "manual" or self.source_id:
            out["source"] = self.source
            out["source_id"] = self.source_id
        return out

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> EvalCase:
        if not isinstance(data, dict):
            raise ValueError("case must be a JSON object")
        raw_replies = data.get("scripted_replies") or ()
        if not isinstance(raw_replies, (list, tuple)) or any(not isinstance(r, dict) for r in raw_replies):
            raise ValueError("scripted_replies must be a list of JSON objects")
        exp_raw = data.get("expected")
        expected = EvalExpectation.from_dict(exp_raw) if exp_raw is not None else EvalExpectation()
        case = cls(
            id=_require_str(data.get("id"), "id"),
            category=str(data.get("category") or ""),
            prompt=_require_str(data.get("prompt"), "prompt"),
            tags=_str_tuple(data.get("tags", ()), "tags"),
            setup_files=_str_dict(data.get("setup_files", {}), "setup_files"),
            approval_mode=str(data.get("approval_mode") or "auto_approve"),
            expected=expected,
            scripted_replies=tuple(dict(r) for r in raw_replies),
            source=str(data.get("source") or "manual"),
            source_id=str(data.get("source_id") or ""),
        )
        case.validate()
        return case


@dataclass(frozen=True)
class EvalCaseResult:
    case_id: str
    category: str
    passed: bool
    status: str
    first_try_plan_ok: bool
    revisions: int
    tokens_in: int
    tokens_out: int
    duration_ms: int
    tools_used: tuple[str, ...] = ()
    reasons: tuple[str, ...] = ()
    #: 扩展指标（Job memory eval 等使用）；旧报告缺失按空对象兼容。
    metrics: dict[str, Any] = field(default_factory=dict)
    #: v2 现场证据与结构化检查项（全部带默认值，100% 兼容旧报告）。
    tokens_cached: int = 0
    checks: tuple[EvalCheck, ...] = ()
    actual_output: str = ""
    trace_steps: tuple[dict[str, Any], ...] = ()
    #: 方案 C pass^k 多次采样预留。
    trials: int = 1
    passed_trials: int = 1

    def to_dict(self) -> dict[str, Any]:
        return {
            "case_id": self.case_id,
            "category": self.category,
            "passed": self.passed,
            "status": self.status,
            "first_try_plan_ok": self.first_try_plan_ok,
            "revisions": self.revisions,
            "tokens_in": self.tokens_in,
            "tokens_out": self.tokens_out,
            "tokens_cached": self.tokens_cached,
            "duration_ms": self.duration_ms,
            "tools_used": list(self.tools_used),
            "reasons": list(self.reasons),
            "checks": [c.to_dict() for c in self.checks],
            "actual_output": self.actual_output,
            "trace_steps": [dict(s) for s in self.trace_steps],
            "trials": self.trials,
            "passed_trials": self.passed_trials,
            "metrics": dict(self.metrics),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> EvalCaseResult:
        passed = bool(data["passed"])
        raw_checks = data.get("checks") or ()
        checks = tuple(EvalCheck.from_dict(c) for c in raw_checks if isinstance(c, dict))
        raw_trace = data.get("trace_steps") or ()
        trace_steps = tuple(dict(s) for s in raw_trace if isinstance(s, dict))
        trials = max(1, int(data.get("trials") or 1))
        raw_pt = data.get("passed_trials")
        passed_trials = (
            int(raw_pt) if isinstance(raw_pt, int) and not isinstance(raw_pt, bool) else (1 if passed else 0)
        )
        return cls(
            case_id=str(data["case_id"]),
            category=str(data["category"]),
            passed=passed,
            status=str(data["status"]),
            first_try_plan_ok=bool(data["first_try_plan_ok"]),
            revisions=int(data["revisions"]),
            tokens_in=int(data["tokens_in"]),
            tokens_out=int(data["tokens_out"]),
            duration_ms=int(data["duration_ms"]),
            tools_used=_str_tuple(data.get("tools_used", ()), "tools_used"),
            reasons=_str_tuple(data.get("reasons", ()), "reasons"),
            metrics=dict(data.get("metrics") or {}),
            tokens_cached=int(data.get("tokens_cached") or 0),
            checks=checks,
            actual_output=str(data.get("actual_output") or ""),
            trace_steps=trace_steps,
            trials=trials,
            passed_trials=passed_trials,
        )


@dataclass(frozen=True)
class EvalSummary:
    total: int
    passed: int
    task_pass_rate: float
    first_try_plan_rate: float
    total_tokens_in: int
    total_tokens_out: int
    p50_ms: int
    p95_ms: int
    by_category: dict[str, dict[str, Any]] = field(default_factory=dict)
    total_tokens_cached: int = 0
    cache_hit_rate: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return {
            "total": self.total,
            "passed": self.passed,
            "task_pass_rate": self.task_pass_rate,
            "first_try_plan_rate": self.first_try_plan_rate,
            "total_tokens_in": self.total_tokens_in,
            "total_tokens_out": self.total_tokens_out,
            "total_tokens_cached": self.total_tokens_cached,
            "cache_hit_rate": self.cache_hit_rate,
            "p50_ms": self.p50_ms,
            "p95_ms": self.p95_ms,
            "by_category": dict(self.by_category),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> EvalSummary:
        return cls(
            total=int(data["total"]),
            passed=int(data["passed"]),
            task_pass_rate=float(data["task_pass_rate"]),
            first_try_plan_rate=float(data["first_try_plan_rate"]),
            total_tokens_in=int(data["total_tokens_in"]),
            total_tokens_out=int(data["total_tokens_out"]),
            p50_ms=int(data["p50_ms"]),
            p95_ms=int(data["p95_ms"]),
            by_category=dict(data.get("by_category") or {}),
            total_tokens_cached=int(data.get("total_tokens_cached") or 0),
            cache_hit_rate=float(data.get("cache_hit_rate") or 0.0),
        )


@dataclass(frozen=True)
class EvalReport:
    meta: dict[str, Any]
    summary: EvalSummary
    cases: tuple[EvalCaseResult, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "meta": dict(self.meta),
            "summary": self.summary.to_dict(),
            "cases": [c.to_dict() for c in self.cases],
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> EvalReport:
        return cls(
            meta=dict(data.get("meta") or {}),
            summary=EvalSummary.from_dict(data["summary"]),
            cases=tuple(EvalCaseResult.from_dict(c) for c in (data.get("cases") or ())),
        )


@dataclass(frozen=True)
class EvalDiff:
    pass_rate_delta: float
    first_try_plan_rate_delta: float
    tokens_delta: int
    p50_ms_delta: int
    regressions: tuple[str, ...] = ()
    improvements: tuple[str, ...] = ()
    cache_hit_rate_delta: float = 0.0
    added_cases: tuple[str, ...] = ()
    removed_cases: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "pass_rate_delta": self.pass_rate_delta,
            "first_try_plan_rate_delta": self.first_try_plan_rate_delta,
            "tokens_delta": self.tokens_delta,
            "p50_ms_delta": self.p50_ms_delta,
            "cache_hit_rate_delta": self.cache_hit_rate_delta,
            "regressions": list(self.regressions),
            "improvements": list(self.improvements),
            "added_cases": list(self.added_cases),
            "removed_cases": list(self.removed_cases),
        }


def _read_case_file(file_path: Path) -> list[EvalCase]:
    raw = json.loads(file_path.read_text(encoding="utf-8"))
    items = raw.get("cases", []) if isinstance(raw, dict) else raw
    if not isinstance(items, list):
        raise ValueError(f"{file_path}: expected JSON array or {{'cases': [...]}}")
    return [EvalCase.from_dict(item) for item in items]


def _case_matches(
    case: EvalCase,
    *,
    categories: tuple[str, ...],
    tags: tuple[str, ...],
    include_mcp: bool,
) -> bool:
    is_mcp = case.category == "mcp" or "mcp" in case.tags
    if is_mcp and not include_mcp:
        return False
    if categories and case.category not in categories:
        return False
    return not (tags and not any(t in case.tags for t in tags))


def load_cases(
    path: Path,
    *,
    categories: tuple[str, ...] = (),
    tags: tuple[str, ...] = (),
    include_mcp: bool = False,
) -> tuple[EvalCase, ...]:
    target = Path(path)
    files = [target] if target.is_file() else sorted(target.glob("*.json"))
    seen_ids: set[str] = set()
    loaded: list[EvalCase] = []
    for file_path in files:
        for case in _read_case_file(file_path):
            if case.id in seen_ids:
                raise ValueError(f"duplicate eval case id: {case.id!r}")
            seen_ids.add(case.id)
            if _case_matches(case, categories=categories, tags=tags, include_mcp=include_mcp):
                loaded.append(case)
    loaded.sort(key=lambda c: c.id)
    return tuple(loaded)


def compare_reports(baseline: EvalReport, current: EvalReport) -> EvalDiff:
    base_map = {c.case_id: c.passed for c in baseline.cases}
    curr_map = {c.case_id: c.passed for c in current.cases}
    regressions = tuple(sorted(cid for cid, ok in base_map.items() if ok and curr_map.get(cid) is False))
    improvements = tuple(sorted(cid for cid, ok in curr_map.items() if ok and base_map.get(cid) is False))
    added_cases = tuple(sorted(cid for cid in curr_map if cid not in base_map))
    removed_cases = tuple(sorted(cid for cid in base_map if cid not in curr_map))
    base_tokens = baseline.summary.total_tokens_in + baseline.summary.total_tokens_out
    curr_tokens = current.summary.total_tokens_in + current.summary.total_tokens_out
    return EvalDiff(
        pass_rate_delta=current.summary.task_pass_rate - baseline.summary.task_pass_rate,
        first_try_plan_rate_delta=current.summary.first_try_plan_rate - baseline.summary.first_try_plan_rate,
        tokens_delta=curr_tokens - base_tokens,
        p50_ms_delta=current.summary.p50_ms - baseline.summary.p50_ms,
        regressions=regressions,
        improvements=improvements,
        cache_hit_rate_delta=current.summary.cache_hit_rate - baseline.summary.cache_hit_rate,
        added_cases=added_cases,
        removed_cases=removed_cases,
    )


def format_report_markdown(report: EvalReport, diff: EvalDiff | None = None) -> str:
    s = report.summary
    lines = [
        f"# JAgent Eval Report ({report.meta.get('mode', '')} / {report.meta.get('model', '')})",
        "",
        f"- **Total**: {s.passed}/{s.total} ({s.task_pass_rate:.1%})",
        f"- **First-try plan rate**: {s.first_try_plan_rate:.1%}",
        f"- **Tokens**: in={s.total_tokens_in}, out={s.total_tokens_out}",
        f"- **Latency**: p50={s.p50_ms}ms, p95={s.p95_ms}ms",
    ]
    if diff is not None:
        lines.extend(
            [
                "",
                "## Comparison vs Baseline",
                f"- Pass rate delta: {diff.pass_rate_delta:+.1%}",
                f"- Tokens delta: {diff.tokens_delta:+d}",
                f"- Regressions: {', '.join(diff.regressions) if diff.regressions else 'none'}",
                f"- Improvements: {', '.join(diff.improvements) if diff.improvements else 'none'}",
            ]
        )
    return "\n".join(lines)
