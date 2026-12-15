"""PES 自动化 Eval 评测引擎（Wave 1）。"""

from __future__ import annotations

from .contracts import (
    EvalCase,
    EvalCaseResult,
    EvalDiff,
    EvalExpectation,
    EvalReport,
    EvalSummary,
    compare_reports,
    format_report_markdown,
    load_cases,
)
from .grader import extract_metrics, grade_case
from .runner import run_case, run_suite

__all__ = [
    "EvalCase",
    "EvalCaseResult",
    "EvalDiff",
    "EvalExpectation",
    "EvalReport",
    "EvalSummary",
    "compare_reports",
    "extract_metrics",
    "format_report_markdown",
    "grade_case",
    "load_cases",
    "run_case",
    "run_suite",
]
