"""High-priority regression tests pinning the 36-bug audit fixes."""

from __future__ import annotations

import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any
from unittest.mock import patch

import httpx
import pytest
from fastapi.testclient import TestClient

from jagent.pes.adapters.ego_mcp import create_ego_mcp_app
from jagent.pes.analytics import query_activity
from jagent.pes.contracts import EventType, ReadBackKind, ReadBackSpec, ToolSpec
from jagent.pes.harness.artifacts import ArtifactStore
from jagent.pes.harness.executor import _read_back
from jagent.pes.harness.sandbox import check_command
from jagent.pes.harness.store import EventStore
from jagent.pes.harness.writer import Writer
from jagent.pes.job_runner import JobSpec
from jagent.pes.model import OpenAICompatibleModel, ScriptedModel
from jagent.pes.pipeline import RequestSpec
from jagent.pes.projection import project
from jagent.pes.subagents.coderunner.env import LocalEphemeralEnv
from jagent.pes.subagents.coderunner.runtime import CodeRunner, _RunSession
from jagent.pes.subagents.coderunner.contracts import CodeRunTask
from jagent.pes.subagents.coderunner.workspace import is_reserved_sandbox_path
from jagent.pes.wiring import build_pes, create_app


def test_h01_double_quoted_backtick_blocked(tmp_path: Path) -> None:
    verdict = check_command('echo "`whoami`"', tmp_path)
    assert not verdict.ok


def test_h02_attached_python_and_node_flags_blocked(tmp_path: Path) -> None:
    for cmd in (
        "python -Ic \"import os; os.remove('x')\"",
        "python -c\"import os; os.remove('x')\"",
        "node --eval=\"fs.rmSync('x')\"",
        "node -r./evil.js",
    ):
        verdict = check_command(cmd, tmp_path)
        assert not verdict.ok, f"expected blocked: {cmd}"


def test_h03_guard_js_normalizes_backslashes(tmp_path: Path) -> None:
    from jagent.pes.harness.sandbox import ensure_guard_files

    guard_dir = ensure_guard_files(tmp_path, protect=())
    guard_js = (guard_dir / "guard.js").read_text(encoding="utf-8")
    assert ".replace(/\\\\/g, '/')" in guard_js
    assert "+ path.sep" not in guard_js


def test_h04_fs_write_dict_passes_read_back(tmp_path: Path) -> None:
    payload = {"k": "值", "items": [1, 2]}
    (tmp_path / "out.json").write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    spec = ToolSpec(
        name="fs.write",
        version="1",
        description="write",
        args_schema={},
        read_back=ReadBackSpec(kind=ReadBackKind.FILE_CONTENT, path_arg="path", expected_arg="content"),
    )
    assert _read_back(spec, {"path": "out.json", "content": payload}, tmp_path) is True


def test_h06_writer_stale_cache_refreshes_on_concurrent_terminal(tmp_path: Path) -> None:
    store = EventStore(tmp_path / "events.db")
    try:
        w1 = Writer(store, "s_h06")
        req_id = "req_h06"
        w1.emit(EventType.RUN_STARTED, {"run_id": req_id, "text": "g", "kind": "request", "env": {}})
        w2 = Writer.from_events(store, store.read(run_id=req_id))
        w2.emit(EventType.RUN_CANCELLED, {"reason": "cancelled"}, run_id=req_id)

        ev = w1.emit(EventType.STEP_STARTED, {"step_id": "t1", "attempt": 1}, run_id=req_id, step_id="t1")
        assert ev.type is EventType.RUN_TRANSITION_REJECTED
    finally:
        store.close()


def test_h07_decide_and_answer_reject_cancelled_or_terminal_runs(tmp_path: Path) -> None:
    app = build_pes(tmp_path, model=ScriptedModel([]), with_mcp=False)
    try:
        req_id = "req_h07"
        Writer(app.store, "s_h07").emit(
            EventType.RUN_STARTED,
            {"run_id": req_id, "text": "g", "kind": "request", "env": {}},
        )
        Writer(app.store, "s_h07").emit(
            EventType.APPROVAL_REQUESTED,
            {"run_id": req_id, "token": "tok_h07", "step_id": "t1", "payload_hash": "h1"},
        )
        app.pipeline.cancel(req_id, "user cancelled")

        with pytest.raises(ValueError, match="not waiting for approval"):
            app.pipeline.decide(req_id, approval_id="tok_h07", decision="approve")
        with pytest.raises(ValueError, match="not waiting for clarification"):
            app.pipeline.answer(req_id, text="more info")
    finally:
        app.close()


def test_h08_replan_invalidated_step_reuses_id_is_not_skipped(tmp_path: Path) -> None:
    store = EventStore(tmp_path / "events.db")
    try:
        w = Writer(store, "s_h08")
        req_id = "req_h08"
        plan_v1 = {"version": 1, "steps": [{"id": "t1", "tool": "fs.read", "args": {"path": "a.txt"}}]}
        plan_v2 = {"version": 2, "steps": [{"id": "t1", "tool": "fs.read", "args": {"path": "b.txt"}}]}
        w.emit(EventType.RUN_STARTED, {"run_id": req_id, "text": "g", "kind": "request", "env": {}})
        w.emit(EventType.PLAN_FROZEN, {"plan": plan_v1, "version": 1, "plan_hash": "h1"}, run_id=req_id)
        w.emit(
            EventType.STEP_STARTED,
            {"step_id": "t1", "attempt": 1, "idempotency_key": "k1"},
            run_id=req_id,
            step_id="t1",
        )
        w.emit(
            EventType.STEP_FINISHED,
            {"step_id": "t1", "status": "ok", "artifact_refs": []},
            run_id=req_id,
            step_id="t1",
        )
        w.emit(
            EventType.PLAN_REVISED,
            {"kind": "replan", "plan": plan_v2, "version": 2, "plan_hash": "h2", "invalidated": ["t1"]},
            run_id=req_id,
        )
        view = project(store.read(run_id=req_id))
        assert "t1" not in view.passed_steps()
    finally:
        store.close()


def test_h11_pipeline_rejects_request_id_path_traversal(tmp_path: Path) -> None:
    app = build_pes(tmp_path, model=ScriptedModel([]), with_mcp=False)
    try:
        with pytest.raises(ValueError, match="request_id"):
            app.pipeline.handle(RequestSpec(text="hello", session_id="s_h11", request_id="../../outside_dir"))
        assert not (tmp_path.parent / "outside_dir").exists()
    finally:
        app.close()


def test_h13_coderunner_read_file_missing_returns_error_not_crash(tmp_path: Path) -> None:
    runner = CodeRunner(ScriptedModel([]), ArtifactStore(tmp_path / "artifacts"))
    task = CodeRunTask(goal="read missing")
    session = _RunSession(task=task, deadline=9999999999.0, cancel=None)
    with LocalEphemeralEnv() as env:
        msg = runner._tool_read_file(env, session, {"path": "does_not_exist.txt"})  # noqa: SLF001
    assert msg.startswith("读取失败：")


def test_h15_coderunner_reserved_path_case_insensitive_and_dot_safe() -> None:
    assert is_reserved_sandbox_path("Inputs/inputs.json") is True
    assert is_reserved_sandbox_path("Outputs/result.json") is True
    assert is_reserved_sandbox_path("./outputs/out.txt") is True
    assert is_reserved_sandbox_path(".inputs/ok.txt") is False


def test_h16_query_activity_no_double_count_for_job_epochs(tmp_path: Path) -> None:
    app = build_pes(tmp_path, model=ScriptedModel([]), with_mcp=False)
    try:
        assert app.jobs is not None
        job = app.jobs.create(JobSpec(goal="multi", max_epochs=2))
        run_id = "req_h16_ep1"
        w = Writer(app.store, f"job:{job.job_id}")
        w.emit(EventType.JOB_EPOCH_STARTED, {"job_id": job.job_id, "epoch": 1, "epoch_run_id": run_id})
        w.emit(EventType.RUN_STARTED, {"run_id": run_id, "text": "multi", "kind": "request", "env": {}})
        w.emit(
            EventType.MODEL_CALLED,
            {
                "stage": "planning",
                "purpose": "planning",
                "duration_ms": 10,
                "tokens_in": 100,
                "tokens_out": 50,
                "tokens_cached": 10,
            },
            run_id=run_id,
        )
        act = query_activity(app.store, app.jobs, kind="all")
        assert act["summary"]["total_tokens_in"] == 100
        assert act["summary"]["total_tokens_out"] == 50
        assert act["summary"]["total_tokens_cached"] == 10
    finally:
        app.close()


def test_h18_ego_mcp_invalid_json_returns_parse_error() -> None:
    client = TestClient(create_ego_mcp_app())
    resp = client.post("/mcp", content=b"{not-json", headers={"Content-Type": "application/json"})
    assert resp.status_code == 200
    assert resp.json()["error"]["code"] == -32700


def test_h19_environment_ping_redacts_query_secret(tmp_path: Path) -> None:
    app = build_pes(tmp_path, model=ScriptedModel([]), with_mcp=False)
    try:
        assert app.environments is not None
        app.environments.upsert(
            env_id="secret_mcp",
            name="secret_mcp",
            url="https://mcp.example.com",
            api_key="super_secret_123",
        )
        client = TestClient(create_app(app))

        class _BoomMCP:
            def __init__(self, *args: Any, **kwargs: Any) -> None:
                pass

            def __enter__(self) -> _BoomMCP:
                return self

            def __exit__(self, *args: Any) -> None:
                pass

            def initialize(self, *, timeout: float | None = None) -> dict[str, Any]:
                raise RuntimeError("connect failed: https://mcp.example.com?key=super_secret_123")

        with patch("jagent.pes.routes_domain.MCPClient", _BoomMCP):
            resp = client.post("/api/environments/secret_mcp/ping")
        assert resp.status_code == 200
        body = resp.json()
        assert body["ok"] is False
        assert "super_secret_123" not in body["error"]
        assert "***" in body["error"]
    finally:
        app.close()


def test_h22_model_concurrent_400_fallback_thread_safe() -> None:
    def _handler(req: httpx.Request) -> httpx.Response:
        body = json.loads(req.content.decode("utf-8"))
        if "enable_thinking" in body:
            return httpx.Response(400, text="unknown parameter: enable_thinking")
        return httpx.Response(200, json={"choices": [{"message": {"content": "ok"}}]})

    model = OpenAICompatibleModel(
        base_url="https://llm.example.com/v1",
        api_key="k",
        model="m",
        extra={"enable_thinking": True},
        transport=httpx.MockTransport(_handler),
    )
    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(lambda _: model.complete(system="sys", prompt="hi"), range(16)))
    assert all(r.text == "ok" for r in results)
