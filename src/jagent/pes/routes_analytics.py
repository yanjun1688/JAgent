"""观测分析 HTTP 路由。"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, FastAPI

from .analytics import query_activity


def register_analytics_routes(api: FastAPI, app: Any, *, repo_root: Any = None) -> None:
    router = APIRouter(tags=["analytics"])

    @router.get("/api/analytics/activity")
    def analytics_activity(
        status: str = "",
        q: str = "",
        page: int = 1,
        page_size: int = 20,
    ) -> dict[str, Any]:
        return query_activity(app.store, status=status, q=q, page=page, page_size=page_size)

    @router.get("/api/workbench/summary")
    def workbench_summary() -> dict[str, Any]:
        """全业务聚合工作台指标：对话、上下文、运维、API 验真与运行观测。"""
        act = query_activity(app.store, page=1, page_size=1)
        chat_sessions = app.copilot_engine.list_sessions() if app.copilot_engine else []
        ctx_sessions = (
            [app.context_assembler.inspect_session(s) for s in app.context_log_store.list_sessions()]
            if app.context_assembler and app.context_log_store
            else []
        )
        ops_ov = app.proactive_monitor.build_overview() if app.proactive_monitor else {}
        executions = app.ops_store.list_executions() if app.ops_store else []
        projects = app.api_projects.list_projects() if app.api_projects else []
        runs_count = sum(len(app.api_projects.list_runs(str(p.get("id") or ""))) for p in projects)
        return {
            "copilot": {
                "sessions_count": len(chat_sessions),
                "messages_count": sum(int(s.get("message_count") or 0) for s in chat_sessions),
                "tools_count": len(app.copilot_engine.registry.list_specs()) if app.copilot_engine else 0,
                "tools_count_note": "tools_count 是注册工具总数；每轮实际按需加载给模型的只是相关子集",
            },
            "context": {
                "sessions_count": len(ctx_sessions),
                "total_tokens_est": sum(int(s.get("total_tokens_est") or 0) for s in ctx_sessions),
                "compactions_count": sum(int(s.get("compactions_count") or 0) for s in ctx_sessions),
            },
            "ops": {
                "services_total": int(ops_ov.get("services_total") or 0),
                "pending_approvals_count": int(ops_ov.get("pending_approvals_count") or 0),
                "active_incidents_count": int(ops_ov.get("active_incidents_count") or 0),
                "executions_total": len(executions),
            },
            "api_studio": {
                "projects_count": len(projects),
                "operations_count": sum(len(p.get("operations") or ()) for p in projects),
                "runs_count": runs_count,
            },
            "activity": dict(act.get("summary") or {}),
        }

    api.include_router(router)
