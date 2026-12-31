"""AI Copilot 会话与自然语言工具调度 HTTP 路由。"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, FastAPI, HTTPException
from pydantic import BaseModel


class CreateSessionIn(BaseModel):
    title: str = ""


class SendMessageIn(BaseModel):
    content: str


def _require_copilot(app: Any) -> Any:
    engine = getattr(app, "copilot_engine", None)
    if engine is None:
        raise HTTPException(status_code=503, detail="copilot engine unavailable")
    return engine


def register_copilot_routes(api: FastAPI, app: Any) -> None:
    """挂载 /api/copilot/* 自然语言对话与工具目录路由。"""
    router = APIRouter(tags=["copilot"])

    @router.get("/api/copilot/tools")
    def list_copilot_tools() -> dict[str, Any]:
        engine = _require_copilot(app)
        return {"tools": engine.registry.list_specs()}

    @router.get("/api/copilot/sessions")
    def list_copilot_sessions() -> dict[str, Any]:
        engine = _require_copilot(app)
        return {"sessions": engine.list_sessions()}

    @router.post("/api/copilot/sessions")
    def create_copilot_session(payload: CreateSessionIn) -> dict[str, Any]:
        engine = _require_copilot(app)
        return dict(engine.create_session(payload.title))

    @router.get("/api/copilot/sessions/{session_id}")
    def get_copilot_session(session_id: str) -> dict[str, Any]:
        engine = _require_copilot(app)
        try:
            return dict(engine.get_session(session_id))
        except KeyError as exc:
            raise HTTPException(status_code=404, detail="session not found") from exc

    @router.delete("/api/copilot/sessions/{session_id}")
    def delete_copilot_session(session_id: str) -> dict[str, Any]:
        engine = _require_copilot(app)
        if not engine.delete_session(session_id):
            raise HTTPException(status_code=404, detail="session not found")
        return {"ok": True}

    @router.post("/api/copilot/sessions/{session_id}/messages")
    def send_copilot_message(session_id: str, payload: SendMessageIn) -> dict[str, Any]:
        engine = _require_copilot(app)
        try:
            return dict(engine.send_message(session_id, payload.content))
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    api.include_router(router)
