"""Remaining read-only platform capabilities exposed as natural-language tools."""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

from jagent.pes.contracts import EventType
from jagent.pes.harness.writer import Writer
from jagent.pes.ports import ModelReply, NoModel
from jagent.pes.wiring import build_pes


class _NoOpModel:
    def complete(self, **kwargs: Any) -> ModelReply:
        return ModelReply(text="{}")


def _emit_run(writer: Writer, run_id: str, *, ok: bool) -> None:
    writer.emit(EventType.RUN_STARTED, {"run_id": run_id, "kind": "api_studio", "env": {}})
    writer.emit(
        EventType.PLAN_FROZEN,
        {
            "plan": {"version": 1, "steps": [{"id": "s1", "tool": "http.get", "args": {}}]},
            "version": 1,
            "plan_hash": "h",
        },
        run_id=run_id,
    )
    if ok:
        writer.emit(EventType.RUN_COMPLETED, {"result": {"verdict": "completed"}}, run_id=run_id)
    else:
        writer.emit(EventType.RUN_FAILED, {"reason": "assertion_failed"}, run_id=run_id)


def _app(tmp_path: Path, model: Any | None = None) -> Any:
    app = build_pes(tmp_path / "data", model=model if model is not None else _NoOpModel(), with_mcp=False)
    assert app.copilot_engine is not None
    app.copilot_engine.registry.set_dynamic_provider(None)
    return app


def test_analytics_workbench_and_unified_run_ledger_tools(tmp_path: Path) -> None:
    app = _app(tmp_path)
    try:
        writer = Writer(app.store, "s_observability")
        _emit_run(writer, "run_ok_1", ok=True)
        _emit_run(writer, "run_ok_2", ok=True)
        _emit_run(writer, "run_fail_1", ok=False)
        reg = app.copilot_engine.registry

        summary = reg.execute("analytics_workbench_summary", {})
        assert summary["ok"] is True
        data = summary["data"]
        assert set(data) >= {"copilot", "context", "ops", "api_studio", "activity"}
        assert data["copilot"]["tools_count"] > 0
        assert data["activity"]["total"] == 3

        activity = reg.execute("analytics_activity", {"page": 1, "page_size": 2})
        assert activity["ok"] is True
        assert activity["data"]["total"] == 3
        assert activity["data"]["total_pages"] == 2
        only_failed = reg.execute("analytics_activity", {"status": "failed"})
        assert only_failed["ok"] is True
        assert [item["id"] for item in only_failed["data"]["items"]] == ["run_fail_1"]

        listed = reg.execute("platform_list_runs", {"limit": 2})
        assert listed["ok"] is True
        assert len(listed["data"]["runs"]) == 2

        for tool in ("platform_get_run", "platform_get_run_console", "platform_verify_run", "platform_export_run"):
            result = reg.execute(tool, {"run_id": "run_ok_1"})
            assert result["ok"] is True, (tool, result.get("error"))
            assert isinstance(result["data"], dict) and result["data"]
        assert reg.execute("platform_get_run", {"run_id": "missing_run"}).get("ok") is False
        health = reg.execute("platform_health", {})
        assert health["ok"] is True and health["data"]["policy"] == "pes-v2"
    finally:
        app.close()


def test_logs_artifact_context_and_copilot_session_tools(tmp_path: Path) -> None:
    app = _app(tmp_path)
    try:
        reg = app.copilot_engine.registry
        marker = "observability-log-probe-42"
        record = logging.LogRecord("jagent.test.observability", logging.WARNING, __file__, 1, marker, (), None)
        app.log_buffer.emit(record)
        logs = reg.execute("platform_get_logs", {"after": -1, "limit": 300})
        assert logs["ok"] is True
        assert any(marker in str(item.get("message")) for item in logs["data"]["logs"])
        assert logs["data"]["next_cursor"] >= 0

        if app.artifacts is None:
            raise AssertionError("artifacts missing")
        artifact = app.artifacts.put_text("artifact-probe-content", mime="text/plain")
        read = reg.execute("platform_read_artifact", {"artifact_id": artifact.artifact_id, "max_chars": 1000})
        assert read["ok"] is True
        assert read["data"]["text"] == "artifact-probe-content"
        assert reg.execute("platform_read_artifact", {"artifact_id": "0" * 64}).get("ok") is False

        sid = app.copilot_engine.create_session("可观测性测试")["session_id"]
        contexts = reg.execute("context_list_sessions", {})
        assert contexts["ok"] is True
        assert any(item["session_id"] == sid for item in contexts["data"]["sessions"])
        sessions = reg.execute("copilot_list_sessions", {})
        assert sessions["ok"] is True
        assert any(item["session_id"] == sid for item in sessions["data"]["sessions"])
        detail = reg.execute("copilot_get_session", {"session_id": sid, "limit": 5})
        assert detail["ok"] is True
        assert detail["data"]["session_id"] == sid
        assert detail["data"]["total_messages"] == 0
        assert reg.execute("copilot_get_session", {"session_id": "chat_missing"}).get("ok") is False
    finally:
        app.close()


def test_observability_tools_are_in_native_schema(tmp_path: Path) -> None:
    app = _app(tmp_path)
    try:
        reg = app.copilot_engine.registry
        names = {tool["name"] for tool in reg.list_specs()}
        expected = {
            "platform_health",
            "analytics_workbench_summary",
            "analytics_activity",
            "platform_list_runs",
            "platform_get_run",
            "platform_get_run_console",
            "platform_verify_run",
            "platform_export_run",
            "platform_get_logs",
            "platform_read_artifact",
            "context_list_sessions",
            "copilot_list_sessions",
            "copilot_get_session",
        }
        assert expected <= names
        schemas = {item["function"]["name"]: item["function"]["parameters"] for item in reg.to_openai_tools()}
        assert schemas["analytics_activity"]["properties"]["page_size"]["type"] == "integer"
        assert schemas["platform_get_logs"]["properties"]["after"]["type"] == "integer"
        assert schemas["platform_read_artifact"]["properties"]["max_chars"]["type"] == "integer"
        assert schemas["platform_get_run"]["properties"]["run_id"]["type"] == "string"
    finally:
        app.close()


def test_observability_tools_work_with_no_model(tmp_path: Path) -> None:
    app = build_pes(tmp_path / "data", model=NoModel(), with_mcp=False)
    try:
        assert app.copilot_engine is not None
        app.copilot_engine.registry.set_dynamic_provider(None)
        result = app.copilot_engine.registry.execute("platform_health", {})
        assert result["ok"] is True
        assert result["data"]["policy"] == "pes-v2"
        assert "model" in result["data"]
    finally:
        app.close()
