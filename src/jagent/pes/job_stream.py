"""E5 异步 SSE 事件流生成器：只读投影 EventStore，支持 Last-Event-ID 断点续传与断连退出。"""

from __future__ import annotations

import asyncio
import json
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from typing import Any

from .contracts import Event, EventType
from .harness.store import EventStore
from .jobs import project_job


def _collect_events(
    store: EventStore,
    job_id: str,
    *,
    after_seq: int,
    include_runs: bool,
) -> tuple[list[Event], bool]:
    job_events = store.read(job_id=job_id)
    if not job_events:
        return [], True
    view = project_job(job_events)
    merged: dict[int, Event] = {ev.seq: ev for ev in job_events if ev.seq > after_seq}
    if include_runs:
        for epoch in view.epochs:
            for ev in store.read(run_id=epoch.epoch_run_id, since_seq=after_seq):
                merged[ev.seq] = ev
    ordered = [merged[seq] for seq in sorted(merged)]
    return ordered, view.terminal


def _format_sse_frame(ev: Event) -> str:
    body: dict[str, Any] = {
        "seq": ev.seq,
        "type": ev.type.value,
        "at": ev.at,
        "step_id": ev.step_id,
        "payload": ev.payload,
    }
    return f"id: {ev.seq}\nevent: {ev.type.value}\ndata: {json.dumps(body, ensure_ascii=False)}\n\n"


async def iter_job_sse(
    store: EventStore,
    job_id: str,
    *,
    is_disconnected: Callable[[], Awaitable[bool]],
    after_seq: int = 0,
    include_runs: bool = True,
    follow: bool = True,
    heartbeat_s: float = 15.0,
) -> AsyncIterator[str]:
    """按全局单调 seq 产出 SSE 帧；到达 job.finished 或客户端断连时自动退出。"""
    cursor = max(0, int(after_seq))
    last_emit = time.monotonic()
    while True:
        if await is_disconnected():
            return
        batch, terminal = _collect_events(store, job_id, after_seq=cursor, include_runs=include_runs)
        for ev in batch:
            cursor = ev.seq
            last_emit = time.monotonic()
            yield _format_sse_frame(ev)
            if ev.type is EventType.JOB_FINISHED:
                return
        if terminal or not follow:
            return
        new_seq = await asyncio.to_thread(store.wait_for_new, cursor, 1.0)
        if await is_disconnected():
            return
        if new_seq <= cursor and (time.monotonic() - last_emit) >= heartbeat_s:
            last_emit = time.monotonic()
            yield ": keep-alive\n\n"
