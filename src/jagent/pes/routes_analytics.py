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

    api.include_router(router)
