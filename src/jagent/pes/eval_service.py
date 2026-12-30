"""后台评测执行与历史快照管理（EvalRunManager）。

把 `run_suite` 的离线/在线运行接入 HTTP 控制面：
1. 每次评测产出独立快照落盘到 `<root>/eval_runs/<run_id>.json`；
2. 可选更新 `data/eval_baseline.json`；
3. 同一时刻只允许一个评测任务运行（并发请求显式拒接）。
"""

from __future__ import annotations

import json
import os
import re
import threading
import uuid
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

from .model import from_env
from .ports import ModelPort

if TYPE_CHECKING:
    from .eval.contracts import EvalCase, EvalReport


class EvalAlreadyRunningError(RuntimeError):
    """已有评测任务在后台运行，拒绝并发启动。"""


_PROMOTE_LOCK = threading.Lock()


def _utc_now() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def validate_eval_run_id(run_id: str) -> str:
    cleaned = (run_id or "").strip()
    if (
        not cleaned
        or "/" in cleaned
        or "\\" in cleaned
        or ".." in cleaned
        or ":" in cleaned
        or any(ord(ch) < 32 for ch in cleaned)
    ):
        raise ValueError(f"invalid eval run_id: {run_id!r}")
    return cleaned


def load_eval_report(eval_runs_dir: Path | None, baseline_path: Path, run_id: str) -> EvalReport | None:
    from .eval.contracts import EvalReport

    cleaned = validate_eval_run_id(run_id)
    if cleaned == "baseline":
        target = baseline_path
    elif eval_runs_dir is not None:
        target = eval_runs_dir / f"{cleaned}.json"
    else:
        return None
    if not target.is_file():
        return None
    try:
        raw = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(raw, dict) or "summary" not in raw:
        return None
    return EvalReport.from_dict(raw)


def diff_eval_runs(
    eval_runs_dir: Path | None,
    baseline_path: Path,
    base_id: str,
    target_id: str,
) -> dict[str, Any] | None:
    from .eval.contracts import compare_reports

    base_report = load_eval_report(eval_runs_dir, baseline_path, base_id)
    target_report = load_eval_report(eval_runs_dir, baseline_path, target_id)
    if base_report is None or target_report is None:
        return None
    diff = compare_reports(base_report, target_report)
    base_by_id = {c.case_id: c for c in base_report.cases}
    target_by_id = {c.case_id: c for c in target_report.cases}
    changed_ids: list[tuple[str, str]] = [
        *((cid, "regression") for cid in diff.regressions),
        *((cid, "improvement") for cid in diff.improvements),
        *((cid, "added") for cid in diff.added_cases),
        *((cid, "removed") for cid in diff.removed_cases),
    ]
    changed_cases: list[dict[str, Any]] = []
    for cid, kind in changed_ids:
        b = base_by_id.get(cid)
        t = target_by_id.get(cid)
        changed_cases.append(
            {
                "case_id": cid,
                "category": (t.category if t else b.category if b else ""),
                "change_type": kind,
                "base_status": b.status if b else "",
                "target_status": t.status if t else "",
                "base_passed": b.passed if b else None,
                "target_passed": t.passed if t else None,
                "target_reasons": list(t.reasons) if t else [],
            }
        )
    return {
        "base_id": base_id,
        "target_id": target_id,
        "base_meta": dict(base_report.meta),
        "target_meta": dict(target_report.meta),
        "base_summary": base_report.summary.to_dict(),
        "target_summary": target_report.summary.to_dict(),
        "diff": diff.to_dict(),
        "changed_cases": changed_cases,
    }


def _safe_mtime(path: Path) -> float:
    try:
        return path.stat().st_mtime
    except OSError:
        return 0.0


def load_eval_history(eval_runs_dir: Path | None, *, limit: int = 20) -> list[dict[str, Any]]:
    """按最新时间倒序读取评测历史快照摘要。"""
    if eval_runs_dir is None or not eval_runs_dir.is_dir():
        return []
    files = sorted(eval_runs_dir.glob("*.json"), key=_safe_mtime, reverse=True)
    rows: list[dict[str, Any]] = []
    for path in files[: max(1, min(int(limit), 100))]:
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not isinstance(raw, dict):
            continue
        raw_meta = raw.get("meta")
        raw_summary = raw.get("summary")
        meta: dict[str, Any] = dict(raw_meta) if isinstance(raw_meta, dict) else {}
        summary: dict[str, Any] = dict(raw_summary) if isinstance(raw_summary, dict) else {}
        rows.append(
            {
                "run_id": str(raw.get("run_id") or path.stem),
                "mode": str(meta.get("mode") or ""),
                "model": str(meta.get("model") or ""),
                "timestamp": str(meta.get("timestamp") or ""),
                "total": int(summary.get("total") or 0),
                "passed": int(summary.get("passed") or 0),
                "pass_rate": float(summary.get("task_pass_rate") or 0.0),
                "p50_ms": int(summary.get("p50_ms") or 0),
                "p95_ms": int(summary.get("p95_ms") or 0),
                "total_tokens_in": int(summary.get("total_tokens_in") or 0),
                "total_tokens_out": int(summary.get("total_tokens_out") or 0),
                "total_tokens_cached": int(summary.get("total_tokens_cached") or 0),
                "cache_hit_rate": float(summary.get("cache_hit_rate") or 0.0),
            }
        )
    rows.sort(key=lambda item: str(item.get("timestamp") or ""), reverse=True)
    return rows


def load_promoted_cases(promoted_dir: Path | None) -> tuple[EvalCase, ...]:
    """读取从真实运行沉淀出的 Eval 用例列表。"""
    from .eval.contracts import EvalCase

    if promoted_dir is None:
        return ()
    target = Path(promoted_dir) / "cases.json"
    if not target.is_file():
        return ()
    try:
        raw = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return ()
    if not isinstance(raw, list):
        return ()
    return tuple(EvalCase.from_dict(item) for item in raw if isinstance(item, dict))


def promote_to_eval_case(
    promoted_dir: Path,
    *,
    source_kind: str,
    source_id: str,
    prompt: str,
    category: str = "flow",
    expected_status: str = "completed",
    must_use_tools: Sequence[str] = (),
) -> EvalCase:
    """将真实运行记录（Run / Job）一键沉淀为 Eval 回归用例。"""
    from .eval.contracts import EvalCase, EvalExpectation

    kind = (source_kind or "").strip().lower()
    if kind not in {"run", "job"}:
        raise ValueError(f"unsupported source_kind: {source_kind!r}")
    sid = (source_id or "").strip()
    if not sid:
        raise ValueError("source_id is required")
    clean_prompt = (prompt or "").strip()
    if not clean_prompt:
        raise ValueError("prompt is required")

    slug = re.sub(r"[^a-zA-Z0-9_]", "_", sid)[-12:]
    case_id = f"promoted_{kind}_{slug}"
    case = EvalCase(
        id=case_id,
        category=category or "flow",
        prompt=clean_prompt,
        tags=("promoted", "online"),
        expected=EvalExpectation(
            status=expected_status or "completed",
            must_use_tools=tuple(str(t) for t in must_use_tools if str(t).strip()),
        ),
        source=f"promoted_from_{kind}",
        source_id=sid,
    )
    case.validate()
    with _PROMOTE_LOCK:
        existing = list(load_promoted_cases(promoted_dir))
        if any(c.id == case_id or c.source_id == sid for c in existing):
            raise FileExistsError(f"eval case already promoted for {sid}")
        promoted_dir.mkdir(parents=True, exist_ok=True)
        payload = [c.to_dict() for c in [*existing, case]]
        target = promoted_dir / "cases.json"
        tmp = promoted_dir / f".cases.{uuid.uuid4().hex}.tmp"
        tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, target)
    return case


class EvalRunManager:
    """单进程后台评测运行器（一次只跑一个，防重入）。"""

    def __init__(self, root: Path, *, cases_dir: Path, baseline_path: Path) -> None:
        self.root = Path(root)
        self.runs_dir = self.root / "eval_runs"
        self.promoted_dir = self.root / "eval_promoted"
        self.cases_dir = Path(cases_dir)
        self.baseline_path = Path(baseline_path)
        self._lock = threading.Lock()
        self._active: dict[str, Any] | None = None

    def status(self) -> dict[str, Any]:
        with self._lock:
            active = dict(self._active) if self._active is not None else None
        return {"running": active is not None, "active_run": active}

    def start(self, mode: str = "offline", *, update_baseline: bool = True) -> dict[str, Any]:
        from .eval import load_cases, run_suite

        norm = (mode or "offline").strip().lower()
        if norm not in {"offline", "online"}:
            raise ValueError(f"unsupported eval mode: {mode!r}")

        model: ModelPort | None = None
        model_name = "offline-scripted"
        if norm == "online":
            env_map = dict(os.environ)
            model = from_env(env_map)
            if model is None:
                raise ValueError("online eval requires configured LLM in environment")
            model_name = env_map.get("LLM_MODEL_NAME") or env_map.get("JAGENT_LLM_MODEL") or "online"

        cases = load_cases(self.cases_dir, include_mcp=False)
        if not cases:
            raise ValueError("no eval cases found")

        run_id = f"eval_{norm}_{uuid.uuid4().hex[:10]}"
        info = {"run_id": run_id, "mode": norm, "model": model_name, "started_at": _utc_now()}
        with self._lock:
            if self._active is not None:
                raise EvalAlreadyRunningError(f"eval already running: {self._active['run_id']}")
            self._active = dict(info)

        def _worker() -> None:
            try:
                report = run_suite(cases, mode=norm, model=model, model_name=model_name, with_mcp=False)
                payload = {**report.to_dict(), "run_id": run_id}
                self.runs_dir.mkdir(parents=True, exist_ok=True)
                snap_tmp = self.runs_dir / f".{run_id}.{uuid.uuid4().hex}.tmp"
                snap_tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
                os.replace(snap_tmp, self.runs_dir / f"{run_id}.json")
                if update_baseline:
                    self.baseline_path.parent.mkdir(parents=True, exist_ok=True)
                    base_tmp = self.baseline_path.parent / f".baseline.{uuid.uuid4().hex}.tmp"
                    base_tmp.write_text(json.dumps(report.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8")
                    os.replace(base_tmp, self.baseline_path)
            finally:
                with self._lock:
                    self._active = None

        threading.Thread(target=_worker, daemon=True).start()
        return {"run_id": run_id, "mode": norm, "status": "running", "started_at": info["started_at"]}
