"""观测与评测 HTTP 路由注册（从 `wiring.create_app` 拆出以降低单文件耦合）。"""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Any

from fastapi import FastAPI, HTTPException

from .analytics import query_activity, query_evals
from .eval_service import EvalAlreadyRunningError, EvalRunManager, diff_eval_runs, promote_to_eval_case

if TYPE_CHECKING:
    from .wiring import PesApp


def register_analytics_routes(api: FastAPI, app: PesApp, *, repo_root: Path) -> None:  # noqa: C901 - 路由集中注册
    """注册 `/api/analytics/*` 活动观测与 Eval 评测路由。"""
    jobs = app.jobs
    if jobs is None:
        raise RuntimeError("JobRunner is not configured for this app")

    eval_manager = EvalRunManager(
        root=app.root,
        cases_dir=repo_root / "evals" / "cases",
        baseline_path=repo_root / "data" / "eval_baseline.json",
    )

    @api.get("/api/analytics/activity")
    def analytics_activity(
        q: str = "",
        kind: str = "all",
        status: str = "",
        page: int = 1,
        page_size: int = 20,
    ) -> dict[str, Any]:
        return query_activity(app.store, jobs, q=q, kind=kind, status=status, page=page, page_size=page_size)

    @api.get("/api/analytics/evals")
    def analytics_evals(
        q: str = "",
        category: str = "",
        mode: str = "all",
        status: str = "all",
        run_id: str = "",
        hide_unrun: bool = False,
        page: int = 1,
        page_size: int = 20,
    ) -> dict[str, Any]:
        try:
            return query_evals(
                repo_root,
                q=q,
                category=category,
                mode=mode,
                status=status,
                run_id=run_id,
                hide_unrun=hide_unrun,
                page=page,
                page_size=page_size,
                eval_runs_dir=eval_manager.runs_dir,
                eval_promoted_dir=eval_manager.promoted_dir,
                active_run=eval_manager.status()["active_run"],
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @api.get("/api/analytics/evals/diff")
    def analytics_evals_diff(base: str, target: str) -> dict[str, Any]:
        try:
            result = diff_eval_runs(eval_manager.runs_dir, eval_manager.baseline_path, base, target)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        if result is None:
            raise HTTPException(status_code=404, detail="eval run not found")
        return result

    @api.post("/api/analytics/evals/promote", status_code=201)
    def promote_analytics_eval(payload: dict[str, Any]) -> dict[str, Any]:
        tools_raw = payload.get("must_use_tools") or ()
        tools = [str(t) for t in tools_raw] if isinstance(tools_raw, (list, tuple)) else []
        try:
            case = promote_to_eval_case(
                eval_manager.promoted_dir,
                source_kind=str(payload.get("source_kind") or ""),
                source_id=str(payload.get("source_id") or ""),
                prompt=str(payload.get("prompt") or ""),
                category=str(payload.get("category") or "flow"),
                expected_status=str(payload.get("expected_status") or "completed"),
                must_use_tools=tools,
            )
            return case.to_dict()
        except FileExistsError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @api.post("/api/analytics/evals/run", status_code=202)
    def run_analytics_eval(payload: dict[str, Any] | None = None) -> dict[str, Any]:
        body = payload or {}
        mode = str(body.get("mode") or "offline")
        update_baseline = bool(body.get("update_baseline", mode == "online"))
        try:
            return eval_manager.start(mode, update_baseline=update_baseline)
        except EvalAlreadyRunningError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
