"""工作台统一对话与多轮任务实时 SSE 流式推送（POST /chat/stream）。

只读投影 EventStore 中的增量事件（job_started / epoch / decision / stage / plan / step），
并在收口完成后流式分片推送结论正文（delta）与完整响应（reply）。
"""

from __future__ import annotations

import asyncio
import json
import re
import threading
from collections.abc import AsyncIterator, Awaitable, Callable
from typing import Any

from .compat import chat_reply
from .contracts import Event, EventType
from .job_runner import JobSpec
from .jobs import JobView
from .pipeline import RequestSpec

_VALID_CHAT_MODES = frozenset({"auto", "single", "multi"})
_MULTI_KEYWORDS = ("多轮", "分阶段", "按阶段")
_NUMBERED_STEP_RE = re.compile(r"(?:^|\n)\s*[1-9][\.、\)]\s*")


def should_use_multi_epoch(text: str, *, mode: str = "auto", has_pending: bool = False) -> bool:
    """确定性路由：判断本次对话应走单轮 PES 还是多轮 JobRunner。"""
    if has_pending:
        return False
    norm = (mode or "auto").strip().lower()
    if norm not in _VALID_CHAT_MODES:
        norm = "auto"
    if norm == "single":
        return False
    if norm == "multi":
        return True
    cleaned = (text or "").strip()
    if any(kw in cleaned for kw in _MULTI_KEYWORDS):
        return True
    return len(cleaned) >= 40 and len(_NUMBERED_STEP_RE.findall(cleaned)) >= 3


def job_chat_reply(app: Any, view: JobView, *, session_id: str) -> dict[str, Any]:
    """把 JobView 投影为统一 ChatReply（兼容单轮字段并附带 mode='multi' / job_id）。"""
    last_run_id = ""
    if view.epochs:
        last_run_id = view.epochs[-1].epoch_run_id
    events = app.store.read(run_id=last_run_id) if last_run_id else []
    reply: dict[str, Any] = (
        chat_reply(events, session_id=session_id)
        if events
        else {
            "status": "answered" if view.status == "completed" else "failed",
            "message": view.reason or view.outcome or "",
            "session_id": session_id,
            "run_id": last_run_id,
        }
    )
    summary_text = str(reply.get("message") or "").strip()
    if not summary_text and view.decisions:
        summary_text = str(view.decisions[-1].get("reason") or "").strip()
    if not summary_text:
        summary_text = view.reason or view.outcome or ""
    if view.status == "completed":
        reply["status"] = "answered"
    elif view.status == "failed" and reply.get("status") not in {"approval", "clarify"}:
        reply["status"] = "failed"
    reply["message"] = summary_text
    raw_delivery = reply.get("delivery")
    delivery: dict[str, Any] = dict(raw_delivery) if isinstance(raw_delivery, dict) else {}
    delivery["interpretation"] = summary_text
    reply["delivery"] = delivery
    reply["mode"] = "multi"
    reply["job_id"] = view.job_id
    reply["job"] = view.to_dict()
    return reply


def format_sse(event: str, data: dict[str, Any]) -> str:
    """格式化单条 SSE 帧。"""
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


def _event_to_sse_frames(ev: Event) -> list[tuple[str, dict[str, Any]]]:
    p = ev.payload or {}
    run_id = str(p.get("run_id") or "")
    if ev.type is EventType.JOB_EPOCH_STARTED:
        return [
            (
                "epoch",
                {
                    "job_id": str(p.get("job_id") or ""),
                    "epoch": int(p.get("epoch") or 1),
                    "run_id": str(p.get("epoch_run_id") or ""),
                },
            )
        ]
    if ev.type is EventType.JOB_DECIDED:
        return [
            (
                "decision",
                {
                    "job_id": str(p.get("job_id") or ""),
                    "epoch": int(p.get("epoch") or 1),
                    "decision": str(p.get("decision") or ""),
                    "reason": str(p.get("reason") or ""),
                },
            )
        ]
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
    if ev.type in (EventType.STEP_STARTED, EventType.STEP_FINISHED):
        status = "running" if ev.type is EventType.STEP_STARTED else str(p.get("status") or "ok")
        item: dict[str, Any] = {
            "step_id": ev.step_id or str(p.get("step_id") or ""),
            "tool": str(p.get("tool") or ""),
            "status": status,
            "run_id": run_id,
        }
        if ev.type is EventType.STEP_FINISHED:
            item["error_code"] = p.get("error_code")
        return [("step", item)]
    return []


def _drain_session_events(
    store: Any,
    *,
    cursor: int,
    session_id: str,
    pending_request_id: str,
    job_id: str = "",
) -> tuple[int, list[str]]:
    frames: list[str] = []
    job_sid = f"job:{job_id}" if job_id else ""
    for ev in store.read(since_seq=cursor):
        cursor = ev.seq
        matches_single = ev.session_id == session_id or (
            bool(pending_request_id) and ev.payload.get("run_id") == pending_request_id
        )
        matches_job = bool(job_sid) and (ev.session_id == job_sid or ev.payload.get("job_id") == job_id)
        if not (matches_single or matches_job):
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
    job_id: str = "",
) -> tuple[dict[str, Any], threading.Event]:
    result_box: dict[str, Any] = {}
    done = threading.Event()

    def _worker() -> None:
        try:
            if job_id:
                final_view = app.jobs.run(job_id)
                result_box["reply"] = job_chat_reply(app, final_view, session_id=session_id)
            elif pending_request_id:
                outcome = app.pipeline.answer(pending_request_id, text=text)
                events = app.store.read(run_id=outcome.request_id)
                reply = chat_reply(events, session_id=session_id)
                reply["mode"] = "single"
                result_box["reply"] = reply
            else:
                outcome = app.pipeline.handle(
                    RequestSpec(
                        text=text,
                        session_id=session_id,
                        workspace_rel=workspace_rel,
                    )
                )
                events = app.store.read(run_id=outcome.request_id)
                reply = chat_reply(events, session_id=session_id)
                reply["mode"] = "single"
                result_box["reply"] = reply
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
    mode: str = "auto",
    max_epochs: int | None = None,
    chunk_size: int = 24,
) -> AsyncIterator[str]:
    """在后台线程运行统一单轮/多轮 PES 管线，并按全局 seq 实时推送 SSE 事件流。"""
    all_existing = app.store.read()
    cursor = all_existing[-1].seq if all_existing else 0
    job_id = ""
    if should_use_multi_epoch(text, mode=mode, has_pending=bool(pending_request_id)):
        created = app.jobs.create(
            JobSpec(
                goal=text,
                max_epochs=max_epochs,
                session_id=session_id,
                workspace_rel=workspace_rel,
            )
        )
        job_id = created.job_id
        yield format_sse(
            "job_started",
            {"job_id": created.job_id, "max_epochs": created.max_epochs, "session_id": session_id},
        )

    result_box, done = _start_pipeline_worker(
        app,
        text=text,
        session_id=session_id,
        workspace_rel=workspace_rel,
        pending_request_id=pending_request_id,
        job_id=job_id,
    )

    while not done.is_set():
        if await is_disconnected():
            return
        cursor, frames = _drain_session_events(
            app.store, cursor=cursor, session_id=session_id, pending_request_id=pending_request_id, job_id=job_id
        )
        for frame in frames:
            yield frame
        await asyncio.sleep(0.05)

    cursor, tail_frames = _drain_session_events(
        app.store, cursor=cursor, session_id=session_id, pending_request_id=pending_request_id, job_id=job_id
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
