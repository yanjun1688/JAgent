"""运行活动观测聚合（基于 EventStore 账本）。"""

from __future__ import annotations

from collections import Counter, defaultdict
from datetime import UTC, datetime
from typing import Any

from .contracts import Event, EventType, payload_run_id
from .harness.store import EventStore
from .projection import project


def _iso_utc(ts: float) -> str:
    return datetime.fromtimestamp(ts, tz=UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _summary_to_str(summary: Any) -> str:
    if isinstance(summary, str):
        return summary
    if isinstance(summary, dict):
        return str(summary.get("conclusion") or summary.get("summary") or "")
    return str(summary or "")


def group_events_by_run(store: EventStore) -> dict[str, list[Event]]:
    grouped: dict[str, list[Event]] = defaultdict(list)
    for ev in store.read():
        rid = payload_run_id(ev)
        if rid:
            grouped[rid].append(ev)
    return grouped


def _build_rows(grouped: dict[str, list[Event]]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for run_id, events in grouped.items():
        view = project(events)
        first_at = events[0].at if events else 0.0
        last_at = events[-1].at if events else 0.0
        tokens_in = sum(int(e.payload.get("tokens_in") or 0) for e in events if e.type is EventType.MODEL_CALLED)
        tokens_out = sum(int(e.payload.get("tokens_out") or 0) for e in events if e.type is EventType.MODEL_CALLED)
        title = str(events[0].payload.get("kind") or run_id) if events else run_id
        rows.append(
            {
                "id": run_id,
                "kind": "run",
                "title": f"{title} ({run_id})",
                "status": view.status,
                "created_at": _iso_utc(first_at),
                "duration_ms": max(0, int((last_at - first_at) * 1000)),
                "tokens_in": tokens_in,
                "tokens_out": tokens_out,
                "epochs_used": 1,
                "max_epochs": 1,
                "replans": 0,
                "failure_reason": _summary_to_str(view.summary) if view.status == "failed" else "",
                "summary_text": _summary_to_str(view.summary),
                "tools": [s.tool for s in view.steps.values()],
                "detail_path": f"/runs/{run_id}",
            }
        )
    rows.sort(key=lambda r: str(r["created_at"]), reverse=True)
    return rows


def query_activity(
    store: EventStore,
    *,
    status: str = "",
    q: str = "",
    page: int = 1,
    page_size: int = 20,
    **_ignored: Any,
) -> dict[str, Any]:
    """基于 EventStore 聚合每次 API 验真/Runbook 执行的运行统计与分页列表。"""
    rows = _build_rows(group_events_by_run(store))
    if status:
        rows = [r for r in rows if r["status"] == status]
    if q.strip():
        needle = q.strip().lower()
        rows = [r for r in rows if needle in str(r["title"]).lower() or needle in str(r["id"]).lower()]

    total = len(rows)
    completed = sum(1 for r in rows if r["status"] == "completed")
    failed = sum(1 for r in rows if r["status"] == "failed")
    waiting = sum(1 for r in rows if r["status"] == "waiting_human")
    cancelled = sum(1 for r in rows if r["status"] == "cancelled")
    dist = Counter(str(r["status"]) for r in rows)
    avg_ms = int(sum(int(r["duration_ms"]) for r in rows) / total) if total else 0
    total_pages = max(1, (total + max(1, page_size) - 1) // max(1, page_size))
    cur_page = max(1, min(page, total_pages))
    start = (cur_page - 1) * max(1, page_size)
    return {
        "summary": {
            "total": total,
            "completed": completed,
            "failed": failed,
            "blocked": 0,
            "waiting_human": waiting,
            "cancelled": cancelled,
            "active": waiting,
            "pass_rate": round(completed / total, 4) if total else 0.0,
            "total_tokens_in": sum(int(r["tokens_in"]) for r in rows),
            "total_tokens_out": sum(int(r["tokens_out"]) for r in rows),
            "avg_duration_ms": avg_ms,
            "total_replans": 0,
        },
        "status_distribution": [{"status": k, "count": v} for k, v in dist.items()],
        "trend": [
            {
                "label": str(r["id"])[-6:],
                "id": r["id"],
                "kind": "run",
                "title": r["title"],
                "created_at": r["created_at"],
                "duration_ms": r["duration_ms"],
                "tokens": int(r["tokens_in"]) + int(r["tokens_out"]),
                "tokens_in": r["tokens_in"],
                "tokens_out": r["tokens_out"],
                "status": r["status"],
            }
            for r in reversed(rows[:20])
        ],
        "failure_reasons": [],
        "items": rows[start : start + max(1, page_size)],
        "page": cur_page,
        "page_size": page_size,
        "total": total,
        "total_pages": total_pages,
    }
