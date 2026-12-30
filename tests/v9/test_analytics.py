"""运行观测分页聚合查询测试（基于 EventStore）。"""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from jagent.pes.contracts import EventType
from jagent.pes.harness.writer import Writer
from jagent.pes.ports import NoModel
from jagent.pes.wiring import build_pes, create_app


def _emit_run(writer: Writer, run_id: str, *, ok: bool) -> None:
    writer.emit(EventType.RUN_STARTED, {"run_id": run_id, "kind": "api_studio", "env": {}})
    writer.emit(
        EventType.PLAN_FROZEN,
        {"plan": {"version": 1, "steps": [{"id": "s1", "tool": "http.get", "args": {}}]}, "version": 1, "plan_hash": "h"},
        run_id=run_id,
    )
    if ok:
        writer.emit(EventType.RUN_COMPLETED, {"result": {"verdict": "completed"}}, run_id=run_id)
    else:
        writer.emit(EventType.RUN_FAILED, {"reason": "assertion_failed"}, run_id=run_id)


def test_analytics_activity_aggregates_filters_and_paginates(tmp_path: Path) -> None:
    app = build_pes(tmp_path, model=NoModel(), with_mcp=False)
    try:
        w = Writer(app.store, "s_analytics")
        _emit_run(w, "run_ok_1", ok=True)
        _emit_run(w, "run_ok_2", ok=True)
        _emit_run(w, "run_fail_1", ok=False)

        client = TestClient(create_app(app))
        p1 = client.get("/api/analytics/activity", params={"page": 1, "page_size": 2})
        assert p1.status_code == 200
        d1 = p1.json()
        assert d1["total"] == 3
        assert d1["total_pages"] == 2
        assert len(d1["items"]) == 2
        assert d1["summary"]["completed"] == 2
        assert d1["summary"]["failed"] == 1

        only_failed = client.get("/api/analytics/activity", params={"status": "failed"}).json()
        assert only_failed["total"] == 1
        assert only_failed["items"][0]["id"] == "run_fail_1"
    finally:
        app.close()
