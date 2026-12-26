"""PES 自动化 Eval 评测引擎（Wave 1）。"""

from __future__ import annotations

from .contracts import (
    EvalCase,
    EvalCaseResult,
    EvalCheck,
    EvalDiff,
    EvalExpectation,
    EvalReport,
    EvalSummary,
    compare_reports,
    format_report_markdown,
    load_cases,
)
from .grader import extract_metrics, grade_case
from .job_memory import (
    JobMemoryCase,
    JobMemoryExpectation,
    load_job_memory_cases,
    run_job_memory_case,
    run_job_memory_suite,
)
from .runner import run_case, run_suite

__all__ = [
    "EvalCase",
    "EvalCaseResult",
    "EvalCheck",
    "EvalDiff",
    "EvalExpectation",
    "EvalReport",
    "EvalSummary",
    "JobMemoryCase",
    "JobMemoryExpectation",
    "compare_reports",
    "extract_metrics",
    "format_report_markdown",
    "grade_case",
    "load_cases",
    "load_job_memory_cases",
    "run_case",
    "run_job_memory_case",
    "run_job_memory_suite",
    "run_suite",
]
