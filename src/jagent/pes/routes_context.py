"""DSH 上下文装配与非破坏性压缩 HTTP 观测路由。"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, FastAPI, HTTPException


def _require_context(app: Any) -> tuple[Any, Any, Any]:
    assembler = getattr(app, "context_assembler", None)
    log_store = getattr(app, "context_log_store", None)
    compaction = getattr(app, "compaction_service", None)
    if assembler is None or log_store is None:
        raise HTTPException(status_code=503, detail="context subsystem not initialized")
    return assembler, log_store, compaction


def _require_session(log_store: Any, session_id: str) -> None:
    if session_id not in set(log_store.list_sessions()):
        raise HTTPException(status_code=404, detail="context session not found")


def register_context_routes(api: FastAPI, app: Any) -> None:
    """挂载 /api/context/* 上下文观测与手动压缩路由。"""
    router = APIRouter()

    @router.get("/api/context/sessions")
    def list_context_sessions() -> dict[str, Any]:
        assembler, log_store, _ = _require_context(app)
        sessions = [assembler.inspect_session(sid) for sid in log_store.list_sessions()]
        return {"sessions": sessions}

    @router.get("/api/context/sessions/{session_id}/inspect")
    def inspect_context_session(session_id: str) -> dict[str, Any]:
        assembler, log_store, _ = _require_context(app)
        _require_session(log_store, session_id)
        return dict(assembler.inspect_session(session_id))

    @router.post("/api/context/sessions/{session_id}/compact")
    def compact_context_session(session_id: str) -> dict[str, Any]:
        _, log_store, compaction = _require_context(app)
        _require_session(log_store, session_id)
        if compaction is None:
            raise HTTPException(status_code=503, detail="compaction service unavailable")
        result = compaction.compact_now(session_id)
        if result is None:
            return {
                "session_id": session_id,
                "compacted": False,
                "summary": "",
                "compacted_events": 0,
                "tokens_saved_est": 0,
            }
        return {
            "session_id": session_id,
            "compacted": True,
            "summary": result.summary,
            "compacted_events": result.compacted_events,
            "tokens_saved_est": result.tokens_saved_est,
        }

    api.include_router(router)
