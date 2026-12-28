"""工作台统一对话实时 SSE 流式推送（POST /chat/stream）。

由 Planner 在 PlanDraft 中自主声明 `needs_more_epochs` 决定是否自动升级为多阶段推进，
用户无需感知单轮/多轮概念；只读投影 EventStore 增量事件并流式推送。
"""

from __future__ import annotations

import asyncio
import json
import threading
from collections.abc import AsyncIterator, Awaitable, Callable
from typing import Any

from .compat import chat_reply
from .contracts import Event, EventType
from .job_runner import JobSpec
from .jobs import JobView
from .pipeline import PesOutcome, RequestSpec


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


def _start_stage1_worker(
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
                result_box["outcome"] = outcome
            else:
                outcome = app.pipeline.handle(
                    RequestSpec(
                        text=text,
                        session_id=session_id,
                        workspace_rel=workspace_rel,
                    )
                )
                result_box["outcome"] = outcome
        except Exception as exc:  # noqa: BLE001
            result_box["error"] = str(exc) or exc.__class__.__name__
        finally:
            done.set()

    threading.Thread(target=_worker, daemon=True).start()
    return result_box, done


def _start_job_worker(app: Any, *, job_id: str, session_id: str) -> tuple[dict[str, Any], threading.Event]:
    result_box: dict[str, Any] = {}
    done = threading.Event()

    def _worker() -> None:
        try:
            final_view = app.jobs.run(job_id)
            result_box["reply"] = job_chat_reply(app, final_view, session_id=session_id)
        except Exception as exc:  # noqa: BLE001
            result_box["error"] = str(exc) or exc.__class__.__name__
        finally:
            done.set()

    threading.Thread(target=_worker, daemon=True).start()
    return result_box, done


async def _pump_until_done(
    app: Any,
    done: threading.Event,
    *,
    cursor: int,
    session_id: str,
    pending_request_id: str,
    job_id: str,
    is_disconnected: Callable[[], Awaitable[bool]],
) -> tuple[int, list[str], bool]:
    """轮询增量事件并写入缓冲区（供单阶段与自动升级多阶段共用）。"""
    out: list[str] = []
    while not done.is_set():
        if await is_disconnected():
            return cursor, out, True
        cursor, frames = _drain_session_events(
            app.store,
            cursor=cursor,
            session_id=session_id,
            pending_request_id=pending_request_id,
            job_id=job_id,
        )
        out.extend(frames)
        if frames:
            return cursor, out, False
        await asyncio.sleep(0.05)
    cursor, tail = _drain_session_events(
        app.store,
        cursor=cursor,
        session_id=session_id,
        pending_request_id=pending_request_id,
        job_id=job_id,
    )
    out.extend(tail)
    return cursor, out, False


async def _stream_worker(
    app: Any,
    done: threading.Event,
    *,
    cursor: int,
    session_id: str,
    pending_request_id: str,
    job_id: str,
    is_disconnected: Callable[[], Awaitable[bool]],
    out_cursor: list[int],
) -> AsyncIterator[str]:
    while True:
        cursor, frames, aborted = await _pump_until_done(
            app,
            done,
            cursor=cursor,
            session_id=session_id,
            pending_request_id=pending_request_id,
            job_id=job_id,
            is_disconnected=is_disconnected,
        )
        out_cursor[0] = cursor
        if aborted:
            return
        for frame in frames:
            yield frame
        if done.is_set() and not frames:
            return


async def _run_adopted_job_sse(
    app: Any,
    *,
    text: str,
    first_run_id: str,
    session_id: str,
    workspace_rel: str,
    max_epochs: int | None,
    cursor_ref: list[int],
    is_disconnected: Callable[[], Awaitable[bool]],
    out_reply: dict[str, Any],
) -> AsyncIterator[str]:
    try:
        adopted = app.jobs.adopt_first_epoch(
            goal=text,
            first_run_id=first_run_id,
            session_id=session_id,
            workspace_rel=workspace_rel,
            max_epochs=max_epochs,
        )
    except ValueError as exc:
        out_reply["error"] = str(exc)
        return
    yield format_sse(
        "job_started",
        {"job_id": adopted.job_id, "max_epochs": adopted.max_epochs, "session_id": session_id},
    )
    jbox, jdone = _start_job_worker(app, job_id=adopted.job_id, session_id=session_id)
    async for frame in _stream_worker(
        app,
        jdone,
        cursor=cursor_ref[0],
        session_id=session_id,
        pending_request_id="",
        job_id=adopted.job_id,
        is_disconnected=is_disconnected,
        out_cursor=cursor_ref,
    ):
        yield frame
    if "error" in jbox:
        out_reply["error"] = jbox["error"]
    elif "reply" in jbox:
        out_reply["reply"] = jbox["reply"]


async def _maybe_adopt_reply_sse(
    app: Any,
    *,
    norm_mode: str,
    pending_request_id: str,
    outcome: PesOutcome,
    text: str,
    session_id: str,
    workspace_rel: str,
    max_epochs: int | None,
    cursor_ref: list[int],
    is_disconnected: Callable[[], Awaitable[bool]],
    out_reply: dict[str, Any],
) -> AsyncIterator[str]:
    if not _should_adopt_job(norm_mode, pending_request_id, outcome):
        reply = chat_reply(app.store.read(run_id=outcome.request_id), session_id=session_id)
        reply["mode"] = "single"
        out_reply["reply"] = reply
        return
    adopted_box: dict[str, Any] = {}
    async for frame in _run_adopted_job_sse(
        app,
        text=text,
        first_run_id=outcome.request_id,
        session_id=session_id,
        workspace_rel=workspace_rel,
        max_epochs=max_epochs,
        cursor_ref=cursor_ref,
        is_disconnected=is_disconnected,
        out_reply=adopted_box,
    ):
        yield frame
    if await is_disconnected():
        return
    if "error" in adopted_box:
        out_reply["error"] = adopted_box["error"]
        return
    if "reply" in adopted_box:
        out_reply["reply"] = adopted_box["reply"]


async def _stream_final_reply(
    reply: dict[str, Any],
    *,
    chunk_size: int,
    is_disconnected: Callable[[], Awaitable[bool]],
) -> AsyncIterator[str]:
    raw_delivery = reply.get("delivery")
    delivery = raw_delivery if isinstance(raw_delivery, dict) else {}
    full_text = str(delivery.get("interpretation") or reply.get("message") or "")
    step = max(1, int(chunk_size))
    for idx in range(0, len(full_text), step):
        if await is_disconnected():
            return
        yield format_sse("delta", {"text": full_text[idx : idx + step]})

    yield format_sse("reply", reply)
    yield format_sse("done", {"ok": True})


def _should_adopt_job(norm_mode: str, pending_request_id: str, outcome: PesOutcome) -> bool:
    return (
        norm_mode == "auto" and not pending_request_id and outcome.status == "completed" and outcome.needs_more_epochs
    )


def _try_create_job(
    app: Any,
    *,
    text: str,
    max_epochs: int | None,
    session_id: str,
    workspace_rel: str,
) -> tuple[Any | None, str | None]:
    try:
        created = app.jobs.create(
            JobSpec(goal=text, max_epochs=max_epochs, session_id=session_id, workspace_rel=workspace_rel)
        )
    except ValueError as exc:
        return None, str(exc)
    return created, None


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
    """实时推送统一对话 SSE：先跑阶段 1，若 Planner 声明 `needs_more_epochs=True` 则自动无缝升级。"""
    all_existing = app.store.read()
    cursor_ref = [all_existing[-1].seq if all_existing else 0]
    norm_mode = (mode or "auto").strip().lower()
    job_id = ""
    if norm_mode == "multi" and not pending_request_id:
        created, create_err = _try_create_job(
            app,
            text=text,
            max_epochs=max_epochs,
            session_id=session_id,
            workspace_rel=workspace_rel,
        )
        if create_err is not None or created is None:
            yield format_sse("error", {"detail": create_err or "invalid job spec"})
            return
        job_id = created.job_id
        yield format_sse(
            "job_started",
            {"job_id": created.job_id, "max_epochs": created.max_epochs, "session_id": session_id},
        )

    box, done = _start_stage1_worker(
        app,
        text=text,
        session_id=session_id,
        workspace_rel=workspace_rel,
        pending_request_id=pending_request_id,
        job_id=job_id,
    )
    async for frame in _stream_worker(
        app,
        done,
        cursor=cursor_ref[0],
        session_id=session_id,
        pending_request_id=pending_request_id,
        job_id=job_id,
        is_disconnected=is_disconnected,
        out_cursor=cursor_ref,
    ):
        yield frame
    if await is_disconnected():
        return
    if "error" in box:
        yield format_sse("error", {"detail": box["error"]})
        return

    if "reply" in box:
        reply = box["reply"]
    else:
        adopted_box: dict[str, Any] = {}
        async for frame in _maybe_adopt_reply_sse(
            app,
            norm_mode=norm_mode,
            pending_request_id=pending_request_id,
            outcome=box["outcome"],
            text=text,
            session_id=session_id,
            workspace_rel=workspace_rel,
            max_epochs=max_epochs,
            cursor_ref=cursor_ref,
            is_disconnected=is_disconnected,
            out_reply=adopted_box,
        ):
            yield frame
        if "error" in adopted_box:
            yield format_sse("error", {"detail": adopted_box["error"]})
            return
        if "reply" not in adopted_box:
            return
        reply = adopted_box["reply"]

    async for frame in _stream_final_reply(reply, chunk_size=chunk_size, is_disconnected=is_disconnected):
        yield frame
