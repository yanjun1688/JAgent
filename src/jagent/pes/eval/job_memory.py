"""长任务记忆离线评测：独立 Job schema/runner，复用 EvalReport 与结果指标。"""

from __future__ import annotations

import json
import tempfile
import time
from collections import Counter
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from ..config import load_config
from ..contracts import EventType, payload_job_id, payload_run_id
from ..job_runner import JobSpec
from ..model import ScriptedModel
from ..ports import ModelPort
from ..wiring import build_pes
from .contracts import EvalCaseResult, EvalReport
from .runner import summarize_results


def _tuple(data: Any, name: str) -> tuple[str, ...]:
    if data is None:
        return ()
    if not isinstance(data, (list, tuple)) or not all(isinstance(x, str) for x in data):
        raise ValueError(f"{name} must be a list of strings")
    return tuple(data)


def _dict_str(data: Any, name: str) -> dict[str, str]:
    if data is None:
        return {}
    if not isinstance(data, dict) or not all(isinstance(k, str) and isinstance(v, str) for k, v in data.items()):
        raise ValueError(f"{name} must be a string map")
    return dict(data)


@dataclass(frozen=True)
class JobMemoryExpectation:
    status: str = "completed"
    epochs: int | None = None
    decisions: tuple[str, ...] = ()
    max_decision_errors: int = 0
    decision_error_codes: tuple[str, ...] = ()
    min_rollups: int = 0
    rollup_generators: tuple[str, ...] = ()
    require_bound_args: bool = False
    max_duplicate_effects: int | None = None
    require_epoch_delta_scope: bool = True
    file_checks: dict[str, str] = field(default_factory=dict)
    forbidden_substrings: tuple[str, ...] = ()

    def validate(self) -> None:
        if self.status not in ("completed", "failed", "blocked", "cancelled"):
            raise ValueError(f"unsupported expected job status: {self.status!r}")
        if self.epochs is not None and self.epochs < 1:
            raise ValueError("epochs must be >= 1")
        if self.max_decision_errors < 0:
            raise ValueError("max_decision_errors must be >= 0")
        _tuple(self.decisions, "decisions")
        _tuple(self.decision_error_codes, "decision_error_codes")
        _tuple(self.rollup_generators, "rollup_generators")
        _dict_str(self.file_checks, "file_checks")
        _tuple(self.forbidden_substrings, "forbidden_substrings")

    @classmethod
    def from_dict(cls, data: Any) -> JobMemoryExpectation:
        if not isinstance(data, dict):
            raise ValueError("expected must be an object")
        epochs = data.get("epochs")
        if epochs is not None and (isinstance(epochs, bool) or not isinstance(epochs, int)):
            raise ValueError("epochs must be an int or null")
        dup = data.get("max_duplicate_effects")
        if dup is not None and (isinstance(dup, bool) or not isinstance(dup, int) or dup < 0):
            raise ValueError("max_duplicate_effects must be non-negative int or null")
        expectation = cls(
            status=str(data.get("status") or "completed"),
            epochs=epochs,
            decisions=_tuple(data.get("decisions"), "decisions"),
            max_decision_errors=int(data.get("max_decision_errors", 0)),
            decision_error_codes=_tuple(data.get("decision_error_codes"), "decision_error_codes"),
            min_rollups=int(data.get("min_rollups", 0)),
            rollup_generators=_tuple(data.get("rollup_generators"), "rollup_generators"),
            require_bound_args=bool(data.get("require_bound_args", False)),
            max_duplicate_effects=dup,
            require_epoch_delta_scope=bool(data.get("require_epoch_delta_scope", True)),
            file_checks=_dict_str(data.get("file_checks"), "file_checks"),
            forbidden_substrings=_tuple(data.get("forbidden_substrings"), "forbidden_substrings"),
        )
        expectation.validate()
        return expectation


@dataclass(frozen=True)
class JobMemoryCase:
    id: str
    prompt: str
    tags: tuple[str, ...] = ()
    setup_files: dict[str, str] = field(default_factory=dict)
    max_epochs: int = 3
    max_steps: int = 8
    job_rollup_after_epochs: int = 3
    job_context_chars: int = 12_000
    expected: JobMemoryExpectation = field(default_factory=JobMemoryExpectation)
    scripted_replies: tuple[dict[str, Any], ...] = ()

    def validate(self) -> None:
        if not self.id or not self.prompt:
            raise ValueError("job memory case requires id and prompt")
        if self.max_epochs < 1 or self.max_steps < 1 or self.job_rollup_after_epochs < 1:
            raise ValueError("max_epochs/max_steps/job_rollup_after_epochs must be >= 1")
        if self.job_context_chars < 1000:
            raise ValueError("job_context_chars must be >= 1000")
        _tuple(self.tags, "tags")
        _dict_str(self.setup_files, "setup_files")
        self.expected.validate()
        if any(not isinstance(reply, dict) for reply in self.scripted_replies):
            raise ValueError("scripted_replies must be JSON objects")

    @classmethod
    def from_dict(cls, data: Any) -> JobMemoryCase:
        if not isinstance(data, dict):
            raise ValueError("job memory case must be an object")
        raw_replies = data.get("scripted_replies") or ()
        if not isinstance(raw_replies, (list, tuple)):
            raise ValueError("scripted_replies must be a list")
        try:
            case = cls(
                id=str(data["id"]),
                prompt=str(data["prompt"]),
                tags=_tuple(data.get("tags"), "tags"),
                setup_files=_dict_str(data.get("setup_files"), "setup_files"),
                max_epochs=int(data.get("max_epochs", 3)),
                max_steps=int(data.get("max_steps", 8)),
                job_rollup_after_epochs=int(data.get("job_rollup_after_epochs", 3)),
                job_context_chars=int(data.get("job_context_chars", 12_000)),
                expected=JobMemoryExpectation.from_dict(data.get("expected") or {}),
                scripted_replies=tuple(dict(reply) for reply in raw_replies),
            )
        except (KeyError, TypeError) as exc:
            raise ValueError(f"invalid job memory case: {exc}") from exc
        case.validate()
        return case


def load_job_memory_cases(path: Path) -> tuple[JobMemoryCase, ...]:
    files = sorted(path.glob("*.json")) if path.is_dir() else [path]
    cases: list[JobMemoryCase] = []
    for file in files:
        raw = json.loads(file.read_text(encoding="utf-8"))
        items = raw.get("cases", []) if isinstance(raw, dict) else raw
        if not isinstance(items, list):
            raise ValueError(f"{file}: cases must be a list")
        cases.extend(JobMemoryCase.from_dict(item) for item in items)
    ids = [case.id for case in cases]
    if len(ids) != len(set(ids)):
        raise ValueError("duplicate job memory case id")
    return tuple(cases)


def _collect(view: Any, all_events: list[Any], job_id: str) -> dict[str, Any]:
    run_ids = {e.epoch_run_id for e in view.epochs}
    calls = [
        event
        for event in all_events
        if event.type is EventType.MODEL_CALLED
        and (payload_run_id(event) in run_ids or payload_job_id(event) == job_id)
    ]
    passed_steps = [
        step for checkpoint in view.checkpoints for step in (checkpoint.get("steps") or []) if isinstance(step, dict)
    ]
    effect_keys = [str(step.get("effect_key") or "") for step in passed_steps if step.get("effect_key")]
    effect_counts = Counter(effect_keys)
    error_codes = []
    for event in all_events:
        if event.type is EventType.JOB_FINISHED and payload_job_id(event) == job_id:
            error = event.payload.get("decision_error")
            if isinstance(error, dict):
                error_codes.append(str(error.get("code") or "unknown"))
    artifacts_seen = {str(a.get("artifact_id") or "") for cp in view.checkpoints for a in (cp.get("artifacts") or [])}
    tools_used = tuple(
        dict.fromkeys(
            str(step.get("tool") or "") for checkpoint in view.checkpoints for step in checkpoint.get("steps") or []
        )
    )
    return {
        "tokens_in": sum(int(event.payload.get("tokens_in") or 0) for event in calls),
        "tokens_out": sum(int(event.payload.get("tokens_out") or 0) for event in calls),
        "model_calls": len(calls),
        "tools_used": tools_used,
        "epochs_used": view.epochs_used,
        "decisions": [epoch.decision for epoch in view.epochs if epoch.decision],
        "decision_error_count": len(error_codes),
        "decision_error_codes": error_codes,
        "rollup_count": len(view.rollups),
        "rollup_levels": sorted({int(r.get("level") or 0) for r in view.rollups}),
        "rollup_generators": [str(r.get("generated_by") or "") for r in view.rollups],
        "passed_step_count": len(passed_steps),
        "bound_args_count": sum(1 for step in passed_steps if step.get("args_source") == "bound"),
        "declared_args_count": sum(1 for step in passed_steps if step.get("args_source") == "declared"),
        "effect_count": len(effect_keys),
        "duplicate_effect_count": sum(count - 1 for count in effect_counts.values() if count > 1),
        "summary_scopes": sorted({str((cp.get("summary") or {}).get("scope") or "request") for cp in view.checkpoints}),
        "artifact_count": len({item for item in artifacts_seen if item}),
    }


def _contract_reasons(
    exp: JobMemoryExpectation, view: Any, metrics: dict[str, Any], passed_steps: list[Any]
) -> list[str]:
    reasons: list[str] = []
    if view.status != exp.status:
        reasons.append(f"status mismatch: expected {exp.status!r}, got {view.status!r}")
    if exp.epochs is not None and metrics["epochs_used"] != exp.epochs:
        reasons.append(f"epochs mismatch: expected {exp.epochs}, got {metrics['epochs_used']}")
    if exp.decisions and tuple(metrics["decisions"]) != exp.decisions:
        reasons.append(f"decisions mismatch: expected {list(exp.decisions)}, got {metrics['decisions']}")
    if metrics["decision_error_count"] > exp.max_decision_errors:
        reasons.append(
            f"decision errors {metrics['decision_error_count']} exceeded {exp.max_decision_errors}: "
            f"{metrics['decision_error_codes']}"
        )
    if exp.decision_error_codes and tuple(metrics["decision_error_codes"]) != exp.decision_error_codes:
        reasons.append(
            f"decision error codes mismatch: expected {list(exp.decision_error_codes)}, "
            f"got {metrics['decision_error_codes']}"
        )
    if metrics["rollup_count"] < exp.min_rollups:
        reasons.append(f"rollups {metrics['rollup_count']} < required {exp.min_rollups}")
    if exp.rollup_generators and tuple(metrics["rollup_generators"]) != exp.rollup_generators:
        reasons.append(
            f"rollup generators mismatch: expected {list(exp.rollup_generators)}, got {metrics['rollup_generators']}"
        )
    if exp.require_bound_args and any(step.get("args_source") != "bound" for step in passed_steps):
        reasons.append("not all passed steps have args_source=bound")
    if exp.max_duplicate_effects is not None and metrics["duplicate_effect_count"] > exp.max_duplicate_effects:
        reasons.append(f"duplicate effects {metrics['duplicate_effect_count']} exceeded {exp.max_duplicate_effects}")
    if exp.require_epoch_delta_scope and metrics["summary_scopes"] != ["epoch_delta"]:
        reasons.append(f"summary scopes not all epoch_delta: {metrics['summary_scopes']}")
    return reasons


def _asset_reasons(exp: JobMemoryExpectation, passed_steps: list[Any], workspace: Path) -> list[str]:
    reasons: list[str] = []
    for rel, expected_sub in exp.file_checks.items():
        target = workspace / rel
        if not target.is_file():
            reasons.append(f"file missing: {rel}")
        elif expected_sub not in target.read_text(encoding="utf-8"):
            reasons.append(f"file {rel} missing expected substring: {expected_sub!r}")
    args_text = "\n".join(str(step.get("args_excerpt") or "") for step in passed_steps)
    for needle in exp.forbidden_substrings:
        if needle in args_text:
            reasons.append(f"forbidden substring present in args evidence: {needle!r}")
    return reasons


def _grade(
    case: JobMemoryCase,
    view: Any,
    metrics: dict[str, Any],
    workspace: Path,
    duration_ms: int,
) -> EvalCaseResult:
    passed_steps = [step for cp in view.checkpoints for step in (cp.get("steps") or []) if isinstance(step, dict)]
    reasons = _contract_reasons(case.expected, view, metrics, passed_steps) + _asset_reasons(
        case.expected, passed_steps, workspace
    )
    all_metrics = {**metrics, "duration_ms": duration_ms}
    return EvalCaseResult(
        case_id=case.id,
        category="job_memory",
        passed=not reasons,
        status=view.status,
        first_try_plan_ok=True,
        revisions=0,
        tokens_in=metrics["tokens_in"],
        tokens_out=metrics["tokens_out"],
        duration_ms=duration_ms,
        tools_used=tuple(metrics["tools_used"]),
        reasons=tuple(reasons),
        metrics=all_metrics,
    )


def run_job_memory_case(
    case: JobMemoryCase, *, mode: str = "offline", model: ModelPort | None = None, base_tmp: Path | None = None
) -> EvalCaseResult:
    case.validate()
    if mode not in ("offline", "online"):
        raise ValueError("mode must be 'offline' or 'online'")
    if mode == "offline" and model is None:
        if not case.scripted_replies:
            raise ValueError(f"offline job memory case {case.id!r} requires scripted_replies")
        model = ScriptedModel(list(case.scripted_replies))
    cfg = load_config()
    cfg = replace(
        cfg,
        budget=replace(
            cfg.budget,
            max_epochs=case.max_epochs,
            max_steps=case.max_steps,
            job_rollup_after_epochs=case.job_rollup_after_epochs,
            job_context_chars=case.job_context_chars,
        ),
    )
    with tempfile.TemporaryDirectory(prefix=f"jagent_job_memory_eval_{case.id}_", dir=base_tmp) as tmp:
        root = Path(tmp)
        job_id = f"eval_{case.id}"
        workspace = root / "jobs" / job_id / "ws"
        workspace.mkdir(parents=True, exist_ok=True)
        for rel, content in case.setup_files.items():
            target = workspace / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(content, encoding="utf-8")
        app = build_pes(root, model=model, config=cfg, with_mcp=False)
        try:
            began = time.monotonic()
            if app.jobs is None:
                raise AssertionError("job runner unavailable")
            view = app.jobs.submit(JobSpec(goal=case.prompt, max_epochs=case.max_epochs, job_id=job_id))
            duration_ms = int((time.monotonic() - began) * 1000)
            all_events = app.store.read()
            metrics = _collect(view, all_events, job_id)
            return _grade(case, view, metrics, workspace, duration_ms)
        finally:
            app.close()


def run_job_memory_suite(
    cases: tuple[JobMemoryCase, ...], *, mode: str = "offline", model: ModelPort | None = None, model_name: str = ""
) -> EvalReport:
    results = tuple(run_job_memory_case(case, mode=mode, model=model) for case in cases)
    cfg = load_config()
    meta = {
        "mode": mode,
        "model": model_name or mode,
        "suite": "job_memory",
        "config_hash": cfg.hash,
        "timestamp": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
    }
    return EvalReport(meta=meta, summary=summarize_results(results), cases=results)
