"""工作台单轮对话实时 SSE 流式推送（POST /chat/stream）。

只读投影 EventStore 中的增量事件（stage / plan / step），
并在收口完成后流式分片推送结论正文（delta）与完整响应（reply）。
"""

from __future__ import annotations

import asyncio
import json
import threading
from collections.abc import AsyncIterator, Awaitable, Callable
from typing import Any

from .compat import chat_reply
from .contracts import Event, EventType
from .pipeline import RequestSpec


def format_sse(event: str, data: dict[str, Any]) -> str:
    """格式化单条 SSE 帧。"""
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


def _event_to_sse_frames(ev: Event) -> list[tuple[str, dict[str, Any]]]:
    p = ev.payload or {}
    run_id = str(p.get("run_id") or "")
    if ev.type is EventType.STAGE_STARTED:
        return [("stage", {"stage": str(p.get("stage") or ""), "run_id": run_id})]
    if ev.type in (EventType.PLAN_FROZEN, EventType.PLAN_REVISED):
        plan_obj = p.get("plan") if isinstance(p.get("plan"), dict) else {}
        raw_steps = plan_obj.get("steps") if isinstance(plan_obj, dict) else []
        steps = [
            {"id": str(s.get("id") or ""), "tool": str(s.get("tool") or "")}
            for s in (raw_steps or ())
            if isinstance(s, dict)
        ]
        return [("plan", {"version": p.get("version", 1), "steps": steps, "run_id": run_id})]
    if ev.type is EventType.STEP_STARTED:
        return [
            (
                "step",
                {
                    "step_id": ev.step_id or str(p.get("step_id") or ""),
                    "tool": str(p.get("tool") or ""),
                    "status": "running",
                    "run_id": run_id,
                },
            )
        ]
    if ev.type is EventType.STEP_FINISHED:
        return [
            (
                "step",
                {
                    "step_id": ev.step_id or str(p.get("step_id") or ""),
                    "tool": str(p.get("tool") or ""),
                    "status": str(p.get("status") or "ok"),
                    "error_code": p.get("error_code"),
                    "run_id": run_id,
                },
            )
        ]
    return []


def _drain_session_events(
    store: Any,
    *,
    cursor: int,
    session_id: str,
    pending_request_id: str,
) -> tuple[int, list[str]]:
    frames: list[str] = []
    for ev in store.read(since_seq=cursor):
        cursor = ev.seq
        if ev.session_id != session_id and (not pending_request_id or ev.payload.get("run_id") != pending_request_id):
            continue
        for evt_name, evt_data in _event_to_sse_frames(ev):
            frames.append(format_sse(evt_name, evt_data))
    return cursor, frames


def _start_pipeline_worker(
    app: Any,
    *,
    text: str,
    session_id: str,
    workspace_rel: str,
    pending_request_id: str,
) -> tuple[dict[str, Any], threading.Event]:
    result_box: dict[str, Any] = {}
    done = threading.Event()

    def _worker() -> None:
        try:
            if pending_request_id:
                outcome = app.pipeline.answer(pending_request_id, text=text)
            else:
                outcome = app.pipeline.handle(
                    RequestSpec(
                        text=text,
                        session_id=session_id,
                        workspace_rel=workspace_rel,
                    )
                )
            events = app.store.read(run_id=outcome.request_id)
            result_box["reply"] = chat_reply(events, session_id=session_id)
        except Exception as exc:  # noqa: BLE001
            result_box["error"] = str(exc) or exc.__class__.__name__
        finally:
            done.set()

    threading.Thread(target=_worker, daemon=True).start()
    return result_box, done


async def iter_chat_sse(
    app: Any,
    *,
    text: str,
    session_id: str,
    workspace_rel: str,
    pending_request_id: str,
    is_disconnected: Callable[[], Awaitable[bool]],
    chunk_size: int = 24,
) -> AsyncIterator[str]:
    """在后台线程运行单轮 PES 管线，并按全局 seq 实时推送 SSE 事件流。"""
    all_existing = app.store.read()
    cursor = all_existing[-1].seq if all_existing else 0
    result_box, done = _start_pipeline_worker(
        app,
        text=text,
        session_id=session_id,
        workspace_rel=workspace_rel,
        pending_request_id=pending_request_id,
    )

    while not done.is_set():
        if await is_disconnected():
            return
        cursor, frames = _drain_session_events(
            app.store, cursor=cursor, session_id=session_id, pending_request_id=pending_request_id
        )
        for frame in frames:
            yield frame
        await asyncio.sleep(0.05)

    cursor, tail_frames = _drain_session_events(
        app.store, cursor=cursor, session_id=session_id, pending_request_id=pending_request_id
    )
    for frame in tail_frames:
        yield frame

    if "error" in result_box:
        yield format_sse("error", {"detail": result_box["error"]})
        return

    reply = result_box["reply"]
    delivery = reply.get("delivery") if isinstance(reply.get("delivery"), dict) else {}
    full_text = str(delivery.get("interpretation") or reply.get("message") or "")
    if full_text:
        step = max(1, int(chunk_size))
        for idx in range(0, len(full_text), step):
            if await is_disconnected():
                return
            yield format_sse("delta", {"text": full_text[idx : idx + step]})

    yield format_sse("reply", reply)
    yield format_sse("done", {"ok": True})
