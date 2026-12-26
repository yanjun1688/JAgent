"""后台评测执行与历史快照管理（EvalRunManager）。

把 `run_suite` 的离线/在线运行接入 HTTP 控制面：
1. 每次评测产出独立快照落盘到 `<root>/eval_runs/<run_id>.json`；
2. 可选更新 `data/eval_baseline.json`；
3. 同一时刻只允许一个评测任务运行（并发请求显式拒接）。
"""

from __future__ import annotations

import json
import os
import threading
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from .model import from_env
from .ports import ModelPort


class EvalAlreadyRunningError(RuntimeError):
    """已有评测任务在后台运行，拒绝并发启动。"""


def _utc_now() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def load_eval_history(eval_runs_dir: Path | None, *, limit: int = 20) -> list[dict[str, Any]]:
    """按最新时间倒序读取评测历史快照摘要。"""
    if eval_runs_dir is None or not eval_runs_dir.is_dir():
        return []
    files = sorted(eval_runs_dir.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True)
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
            }
        )
    rows.sort(key=lambda item: str(item.get("timestamp") or ""), reverse=True)
    return rows


class EvalRunManager:
    """单进程后台评测运行器（一次只跑一个，防重入）。"""

    def __init__(self, root: Path, *, cases_dir: Path, baseline_path: Path) -> None:
        self.root = Path(root)
        self.runs_dir = self.root / "eval_runs"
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
                (self.runs_dir / f"{run_id}.json").write_text(
                    json.dumps(payload, ensure_ascii=False, indent=2),
                    encoding="utf-8",
                )
                if update_baseline:
                    self.baseline_path.parent.mkdir(parents=True, exist_ok=True)
                    self.baseline_path.write_text(
                        json.dumps(report.to_dict(), ensure_ascii=False, indent=2),
                        encoding="utf-8",
                    )
            finally:
                with self._lock:
                    self._active = None

        threading.Thread(target=_worker, daemon=True).start()
        return {"run_id": run_id, "mode": norm, "status": "running", "started_at": info["started_at"]}
