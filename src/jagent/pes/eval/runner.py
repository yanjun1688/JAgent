"""Eval Hermetic 运行器（离线 Scripted / 在线真实模型）。"""

from __future__ import annotations

import tempfile
import time
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from ..config import load_config
from ..model import ScriptedModel
from ..pipeline import RequestSpec
from ..ports import ModelPort
from ..wiring import build_pes
from .contracts import EvalCase, EvalCaseResult, EvalReport, EvalSummary
from .grader import grade_case


def _write_setup_files(workspace: Path, setup_files: dict[str, str]) -> None:
    workspace.mkdir(parents=True, exist_ok=True)
    for rel_path, content in setup_files.items():
        target = workspace / rel_path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")


def _percentile(sorted_vals: list[int], pct: float) -> int:
    if not sorted_vals:
        return 0
    idx = min(len(sorted_vals) - 1, max(0, int(round((len(sorted_vals) - 1) * pct))))
    return sorted_vals[idx]


def summarize_results(results: Sequence[EvalCaseResult]) -> EvalSummary:
    total = len(results)
    passed = sum(1 for r in results if r.passed)
    first_try = sum(1 for r in results if r.first_try_plan_ok)
    durations = sorted(r.duration_ms for r in results)
    by_cat: dict[str, dict[str, Any]] = {}
    for res in results:
        bucket = by_cat.setdefault(res.category, {"total": 0, "passed": 0, "pass_rate": 0.0})
        bucket["total"] += 1
        if res.passed:
            bucket["passed"] += 1
    for bucket in by_cat.values():
        bucket["pass_rate"] = bucket["passed"] / bucket["total"] if bucket["total"] else 0.0
    tokens_in = sum(r.tokens_in for r in results)
    tokens_out = sum(r.tokens_out for r in results)
    tokens_cached = sum(r.tokens_cached for r in results)
    cache_hit_rate = round(tokens_cached / tokens_in, 4) if tokens_in > 0 else 0.0
    return EvalSummary(
        total=total,
        passed=passed,
        task_pass_rate=passed / total if total else 0.0,
        first_try_plan_rate=first_try / total if total else 0.0,
        total_tokens_in=tokens_in,
        total_tokens_out=tokens_out,
        total_tokens_cached=tokens_cached,
        cache_hit_rate=cache_hit_rate,
        p50_ms=_percentile(durations, 0.5),
        p95_ms=_percentile(durations, 0.95),
        by_category=by_cat,
    )


def run_case(
    case: EvalCase,
    *,
    mode: str = "offline",
    model: ModelPort | None = None,
    with_mcp: bool = False,
    base_tmp: Path | None = None,
) -> EvalCaseResult:
    case.validate()
    if mode not in ("offline", "online"):
        raise ValueError(f"mode must be 'offline' or 'online', got {mode!r}")

    effective_model = model
    if mode == "offline" and effective_model is None:
        if not case.scripted_replies:
            raise ValueError(f"offline case {case.id!r} requires scripted_replies or explicit model")
        effective_model = ScriptedModel(list(case.scripted_replies))

    with tempfile.TemporaryDirectory(prefix=f"jagent_eval_{case.id}_", dir=base_tmp) as tmp_str:
        root = Path(tmp_str)
        req_id = f"eval_{case.id}"
        workspace = root / "ws" / req_id
        _write_setup_files(workspace, case.setup_files)
        app = build_pes(root, model=effective_model, with_mcp=(with_mcp if mode == "online" else False))
        try:
            t0 = time.monotonic()
            outcome = app.pipeline.handle(RequestSpec(text=case.prompt, session_id=req_id, request_id=req_id))
            rounds = 0
            while case.approval_mode == "auto_approve" and outcome.status == "waiting_human" and outcome.approval_id:
                rounds += 1
                if rounds > 5:
                    break
                outcome = app.pipeline.decide(req_id, approval_id=outcome.approval_id, decision="approve")
            duration_ms = int((time.monotonic() - t0) * 1000)
            return grade_case(case, outcome.view, workspace, duration_ms)
        finally:
            app.close()


def run_suite(
    cases: Sequence[EvalCase],
    *,
    mode: str = "offline",
    model: ModelPort | None = None,
    model_name: str = "",
    with_mcp: bool = False,
) -> EvalReport:
    results = tuple(run_case(case, mode=mode, model=model, with_mcp=with_mcp) for case in cases)
    cfg = load_config()
    meta = {
        "schema_version": 2,
        "trials": 1,
        "mode": mode,
        "model": model_name or mode,
        "config_hash": cfg.hash,
        "timestamp": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
    }
    return EvalReport(meta=meta, summary=summarize_results(results), cases=results)
