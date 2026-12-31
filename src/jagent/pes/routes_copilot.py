"""AI Copilot 会话与自然语言工具调度 HTTP 路由。"""

from __future__ import annotations

import json
from collections.abc import Iterator
from typing import Any

from fastapi import APIRouter, FastAPI, HTTPException
from fastapi.responses import StreamingResponse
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


def _register_session_routes(router: APIRouter, app: Any) -> None:
    @router.get("/api/copilot/tools")
    def list_copilot_tools() -> dict[str, Any]:
        return {"tools": _require_copilot(app).registry.list_specs()}

    @router.get("/api/copilot/sessions")
    def list_copilot_sessions() -> dict[str, Any]:
        return {"sessions": _require_copilot(app).list_sessions()}

    @router.post("/api/copilot/sessions")
    def create_copilot_session(payload: CreateSessionIn) -> dict[str, Any]:
        return dict(_require_copilot(app).create_session(payload.title))

    @router.get("/api/copilot/sessions/{session_id}")
    def get_copilot_session(session_id: str) -> dict[str, Any]:
        try:
            return dict(_require_copilot(app).get_session(session_id))
        except KeyError as exc:
            raise HTTPException(status_code=404, detail="session not found") from exc

    @router.delete("/api/copilot/sessions/{session_id}")
    def delete_copilot_session(session_id: str) -> dict[str, Any]:
        if not _require_copilot(app).delete_session(session_id):
            raise HTTPException(status_code=404, detail="session not found")
        return {"ok": True}


def _register_message_routes(router: APIRouter, app: Any) -> None:
    @router.post("/api/copilot/sessions/{session_id}/messages")
    def send_copilot_message(session_id: str, payload: SendMessageIn) -> dict[str, Any]:
        try:
            return dict(_require_copilot(app).send_message(session_id, payload.content))
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.post("/api/copilot/sessions/{session_id}/messages/stream")
    def stream_copilot_message(session_id: str, payload: SendMessageIn) -> StreamingResponse:
        engine = _require_copilot(app)
        if not payload.content.strip():
            raise HTTPException(status_code=400, detail="消息内容不能为空")

        def event_stream() -> Iterator[str]:
            for item in engine.stream_message(session_id, payload.content):
                ev = str(item.get("event") or "message")
                data = json.dumps(item.get("data") or {}, ensure_ascii=False)
                yield f"event: {ev}\ndata: {data}\n\n"

        return StreamingResponse(event_stream(), media_type="text/event-stream")


def register_copilot_routes(api: FastAPI, app: Any) -> None:
    """挂载 /api/copilot/* 自然语言对话与工具目录路由。"""
    router = APIRouter(tags=["copilot"])
    _register_session_routes(router, app)
    _register_message_routes(router, app)
    api.include_router(router)
