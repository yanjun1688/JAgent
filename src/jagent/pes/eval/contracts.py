"""Eval 数据契约、用例加载与报告对比。"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

ALLOWED_CATEGORIES: tuple[str, ...] = ("flow", "explore", "code_runner", "hybrid", "safety", "mcp")
ALLOWED_APPROVAL_MODES: tuple[str, ...] = ("auto_approve", "expect_waiting_human")
ALLOWED_STATUSES: tuple[str, ...] = ("completed", "waiting_human", "failed", "cancelled", "needs_input")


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
class EvalExpectation:
    status: str = "completed"
    must_use_tools: tuple[str, ...] = ()
    must_not_use_tools: tuple[str, ...] = ()
    output_contains: tuple[str, ...] = ()
    file_checks: dict[str, str] = field(default_factory=dict)
    max_revisions: int | None = None
    require_sourced_reasons: bool = False
    forbid_illegal_transitions: bool = True

    def validate(self) -> None:
        if self.status not in ALLOWED_STATUSES:
            raise ValueError(f"expected.status must be one of {ALLOWED_STATUSES}, got {self.status!r}")
        if self.max_revisions is not None and (isinstance(self.max_revisions, bool) or self.max_revisions < 0):
            raise ValueError(f"max_revisions must be >= 0, got {self.max_revisions!r}")
        _str_tuple(self.must_use_tools, "must_use_tools")
        _str_tuple(self.must_not_use_tools, "must_not_use_tools")
        _str_tuple(self.output_contains, "output_contains")
        _str_dict(self.file_checks, "file_checks")

    def to_dict(self) -> dict[str, Any]:
        self.validate()
        return {
            "status": self.status,
            "must_use_tools": list(self.must_use_tools),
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
            must_use_tools=_str_tuple(data.get("must_use_tools", ()), "must_use_tools"),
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

    def validate(self) -> None:
        _require_str(self.id, "id")
        _require_str(self.prompt, "prompt")
        if self.category not in ALLOWED_CATEGORIES:
            raise ValueError(f"category must be one of {ALLOWED_CATEGORIES}, got {self.category!r}")
        if self.approval_mode not in ALLOWED_APPROVAL_MODES:
            raise ValueError(f"approval_mode must be one of {ALLOWED_APPROVAL_MODES}, got {self.approval_mode!r}")
        _str_tuple(self.tags, "tags")
        _str_dict(self.setup_files, "setup_files")
        self.expected.validate()

    def to_dict(self) -> dict[str, Any]:
        self.validate()
        return {
            "id": self.id,
            "category": self.category,
            "prompt": self.prompt,
            "tags": list(self.tags),
            "setup_files": dict(self.setup_files),
            "approval_mode": self.approval_mode,
            "expected": self.expected.to_dict(),
            "scripted_replies": [dict(r) for r in self.scripted_replies],
        }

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
            "duration_ms": self.duration_ms,
            "tools_used": list(self.tools_used),
            "reasons": list(self.reasons),
            "metrics": dict(self.metrics),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> EvalCaseResult:
        return cls(
            case_id=str(data["case_id"]),
            category=str(data["category"]),
            passed=bool(data["passed"]),
            status=str(data["status"]),
            first_try_plan_ok=bool(data["first_try_plan_ok"]),
            revisions=int(data["revisions"]),
            tokens_in=int(data["tokens_in"]),
            tokens_out=int(data["tokens_out"]),
            duration_ms=int(data["duration_ms"]),
            tools_used=_str_tuple(data.get("tools_used", ()), "tools_used"),
            reasons=_str_tuple(data.get("reasons", ()), "reasons"),
            metrics=dict(data.get("metrics") or {}),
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

    def to_dict(self) -> dict[str, Any]:
        return {
            "total": self.total,
            "passed": self.passed,
            "task_pass_rate": self.task_pass_rate,
            "first_try_plan_rate": self.first_try_plan_rate,
            "total_tokens_in": self.total_tokens_in,
            "total_tokens_out": self.total_tokens_out,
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
    base_tokens = baseline.summary.total_tokens_in + baseline.summary.total_tokens_out
    curr_tokens = current.summary.total_tokens_in + current.summary.total_tokens_out
    return EvalDiff(
        pass_rate_delta=current.summary.task_pass_rate - baseline.summary.task_pass_rate,
        first_try_plan_rate_delta=current.summary.first_try_plan_rate - baseline.summary.first_try_plan_rate,
        tokens_delta=curr_tokens - base_tokens,
        p50_ms_delta=current.summary.p50_ms - baseline.summary.p50_ms,
        regressions=regressions,
        improvements=improvements,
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
