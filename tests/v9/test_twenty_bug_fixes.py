"""20-bug audit regression tests (B1–B11 backend fixes)."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any
from unittest.mock import patch

import httpx
import pytest
from fastapi.testclient import TestClient

from jagent.pes.adapters.mcp import MCPClient, MCPError
from jagent.pes.chat_stream import _run_adopted_job_sse
from jagent.pes.contracts import EventType
from jagent.pes.conversation_memory import ConversationTurn, format_conversation_digest
from jagent.pes.eval_service import load_eval_history, promote_to_eval_case, validate_eval_run_id
from jagent.pes.harness.writer import Writer
from jagent.pes.projection import RequestView
from jagent.pes.job_executor import JobExecutor, JobQueueFullError
from jagent.pes.job_runner import JobSpec
from jagent.pes.skill_packages import fetch_skill_markdown_from_url, stage_skill_scripts_to_workspace
from jagent.pes.skills import SkillStore
from jagent.pes.model import ScriptedModel
from jagent.pes.wiring import build_pes, create_app


def test_b1_chat_stream_adopted_job_disconnect_no_keyerror(tmp_path: Path) -> None:
    app = build_pes(tmp_path, model=ScriptedModel([]), with_mcp=False)
    try:
        req_id = "req_b1_first"
        Writer(app.store, "s_b1").emit(
            EventType.RUN_STARTED,
            {"run_id": req_id, "text": "goal", "kind": "request", "env": {}},
        )
        Writer(app.store, "s_b1").emit(
            EventType.RUN_COMPLETED,
            {"run_id": req_id, "summary": "done", "needs_more_epochs": True},
        )
        out_reply: dict[str, Any] = {}
        cursor_ref = [0]

        async def _always_disconnected() -> bool:
            return True

        async def _drain() -> list[str]:
            frames: list[str] = []
            async for frame in _run_adopted_job_sse(
                app,
                text="goal",
                first_run_id=req_id,
                session_id="s_b1",
                workspace_rel="",
                max_epochs=2,
                cursor_ref=cursor_ref,
                is_disconnected=_always_disconnected,
                out_reply=out_reply,
            ):
                frames.append(frame)
            return frames

        frames = asyncio.run(_drain())
        assert any("job_started" in f for f in frames)
        import time

        assert app.jobs is not None
        deadline = time.monotonic() + 3.0
        while time.monotonic() < deadline:
            jobs = app.jobs.list_jobs(limit=10)
            if jobs and jobs[0].terminal:
                break
            time.sleep(0.05)
    finally:
        app.close()


def test_b2_invalid_max_epochs_returns_400_and_sse_error(tmp_path: Path) -> None:
    app = build_pes(tmp_path, model=ScriptedModel([]), with_mcp=False)
    try:
        client = TestClient(create_app(app))
        resp = client.post("/chat", json={"text": "hello", "mode": "multi", "max_epochs": 999})
        assert resp.status_code == 400
        assert "max_epochs" in resp.json()["detail"]

        with client.stream("POST", "/chat/stream", json={"text": "hello", "mode": "multi", "max_epochs": 999}) as s:
            assert s.status_code == 200
            body = "".join(s.iter_text())
        assert "event: error" in body
        assert "max_epochs" in body
    finally:
        app.close()


def test_b3_job_runner_cancel_during_decider_transitions_to_cancelled(tmp_path: Path) -> None:
    app = build_pes(tmp_path, model=ScriptedModel([]), with_mcp=False)
    try:
        assert app.jobs is not None
        view = app.jobs.create(JobSpec(goal="cancel mid decider", max_epochs=2))
        run_id = "req_b3_epoch1"
        Writer(app.store, f"job:{view.job_id}").emit(
            EventType.JOB_EPOCH_STARTED,
            {"job_id": view.job_id, "epoch": 1, "epoch_run_id": run_id},
        )
        Writer(app.store, f"job:{view.job_id}").emit(
            EventType.RUN_STARTED,
            {"run_id": run_id, "text": view.goal, "kind": "request", "env": {}},
        )
        Writer(app.store, f"job:{view.job_id}").emit(
            EventType.RUN_COMPLETED, {"run_id": run_id, "summary": "epoch 1 done"}
        )

        def _cancelling_decider(job_id: str, _v: Any, _e: int) -> None:
            app.jobs.cancel(job_id, "cancelled_during_decider")  # type: ignore[union-attr]
            return None

        completed_rv = RequestView(request_id=run_id, status="completed", terminal=True)
        with (
            patch("jagent.pes.job_runner.project", return_value=completed_rv),
            patch("jagent.pes.job_runner.build_checkpoint", return_value={"epoch": 1, "digest": "d1", "steps": []}),
            patch.object(app.jobs, "_ask_decider", side_effect=_cancelling_decider),
        ):
            final = app.jobs.run(view.job_id)
        assert final.status == "cancelled"
        assert final.reason == "cancelled_during_decider"
    finally:
        app.close()


def test_b4_job_executor_submit_async_no_orphan_when_enqueue_fails(tmp_path: Path) -> None:
    app = build_pes(tmp_path, model=ScriptedModel([]), with_mcp=False)
    try:
        assert app.jobs is not None
        executor = JobExecutor(app.jobs, max_workers=1, max_queued=0)
        try:
            with (
                patch.object(executor, "_enqueue", side_effect=JobQueueFullError("full")),
                pytest.raises(JobQueueFullError),
            ):
                executor.submit_async(JobSpec(goal="should fail cleanly", max_epochs=1))
            jobs = app.jobs.list_jobs(limit=10)
            assert len(jobs) == 1
            assert jobs[0].status == "failed"
            assert "enqueue_failed" in jobs[0].reason
        finally:
            executor.shutdown(cancel_active=False, timeout=1.0)
    finally:
        app.close()


def test_b5_skill_update_preserves_package_metadata(tmp_path: Path) -> None:
    store = SkillStore(tmp_path / "skills.json")
    item = store.import_from_markdown(
        "---\nname: pkg-meta\ndescription: meta test\nversion: 2.1.0\n---\n\nRun step 1.\n",
        scripts={"scripts/helper.py": "print('ok')\n"},
        source_type="paste",
        source_ref="clipboard",
    )
    updated = store.update(item.id, enabled=False)
    assert updated.enabled is False
    assert updated.version == "2.1.0"
    assert updated.source_type == "paste"
    assert updated.source_ref == "clipboard"
    assert updated.scripts == ("scripts/helper.py",)


def test_b6_skill_url_import_blocks_private_loopback_ssrf() -> None:
    for bad_url in (
        "http://127.0.0.1:8000/SKILL.md",
        "http://169.254.169.254/latest/meta-data",
        "http://10.0.0.1/SKILL.md",
        "http://localhost/SKILL.md",
    ):
        with pytest.raises(ValueError):
            fetch_skill_markdown_from_url(bad_url)


def test_b7_skill_symlink_traversal_blocked(tmp_path: Path) -> None:
    store = SkillStore(tmp_path / "skills.json")
    item = store.import_from_markdown(
        "---\nname: sym-check\ndescription: symlink check\n---\n\nStep 1\n",
        scripts={"scripts/ok.py": "print('safe')\n"},
    )
    pkg_dir = tmp_path / "skill_packages" / item.id
    ws_dir = tmp_path / "ws"
    secret = tmp_path / "secret.txt"
    secret.write_text("TOP_SECRET", encoding="utf-8")

    # Simulate symlinked file via Path.is_symlink returning True for secret-like path
    orig_is_symlink = Path.is_symlink

    def _fake_is_symlink(self: Path) -> bool:
        if self.name == "ok.py":
            return True
        return orig_is_symlink(self)

    with patch.object(Path, "is_symlink", _fake_is_symlink):
        files_resp = store.read_files(item.id)
        paths = [f["path"] for f in files_resp["files"]]
        assert "scripts/ok.py" not in paths
        staged = stage_skill_scripts_to_workspace(pkg_dir, item.id, ws_dir)
        assert staged == []


def test_b8_format_conversation_digest_zero_recent_turns() -> None:
    turns = [
        ConversationTurn(request_id="r1", user_text="hello", assistant_text="world", end_seq=2),
        ConversationTurn(request_id="r2", user_text="foo", assistant_text="bar", end_seq=4),
    ]
    assert format_conversation_digest(None, turns, recent_turns=0, max_chars=2000) == ""


def test_b9_eval_run_id_and_history_and_atomic_promote(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="invalid eval run_id"):
        validate_eval_run_id("C:escape")

    runs_dir = tmp_path / "eval_runs"
    runs_dir.mkdir()
    bad_file = runs_dir / "bad.json"
    bad_file.write_text(json.dumps({"run_id": "bad", "summary": {}}), encoding="utf-8")
    orig_stat = Path.stat

    def _flaky_stat(self: Path, *args: Any, **kwargs: Any) -> Any:
        if self.name == "bad.json":
            raise OSError("vanished")
        return orig_stat(self, *args, **kwargs)

    with patch.object(Path, "stat", _flaky_stat):
        rows = load_eval_history(runs_dir, limit=10)
        assert len(rows) == 1

    promoted_dir = tmp_path / "eval_promoted"
    case = promote_to_eval_case(promoted_dir, source_kind="run", source_id="req_abc", prompt="check")
    assert case.source_id == "req_abc"
    assert (promoted_dir / "cases.json").is_file()


def test_b10_mcp_invalid_json_and_ping_closes_client(tmp_path: Path) -> None:
    def _html_handler(_req: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text="<html>bad gateway</html>")

    client = MCPClient("https://mcp.example.com", timeout=2.0)
    mock_http = httpx.Client(transport=httpx.MockTransport(_html_handler))
    try:
        with (
            patch.object(client, "_http_client", return_value=mock_http),
            pytest.raises(MCPError, match="Invalid JSON"),
        ):
            client._post({"jsonrpc": "2.0", "method": "ping"})  # noqa: SLF001
    finally:
        mock_http.close()
        client.close()

    app = build_pes(tmp_path, model=ScriptedModel([]), with_mcp=False)
    try:
        assert app.environments is not None
        app.environments.upsert(env_id="demo_mcp", name="demo_mcp", url="https://mcp.example.com")
        api_client = TestClient(create_app(app))
        closed = {"flag": False}

        class _FakeMCP:
            def __init__(self, *args: Any, **kwargs: Any) -> None:
                pass

            def __enter__(self) -> _FakeMCP:
                return self

            def __exit__(self, *args: Any) -> None:
                closed["flag"] = True

            def initialize(self, *, timeout: float | None = None) -> dict[str, Any]:
                return {}

            def list_tools(self, *, timeout: float | None = None) -> list[dict[str, Any]]:
                return []

        with patch("jagent.pes.routes_domain.MCPClient", _FakeMCP):
            resp = api_client.post("/api/environments/demo_mcp/ping")
        assert resp.status_code == 200
        assert closed["flag"] is True
    finally:
        app.close()


def test_b11_cancel_unknown_404_and_pipeline_timer_cleanup(tmp_path: Path) -> None:
    app = build_pes(tmp_path, model=ScriptedModel([]), with_mcp=False)
    try:
        api_client = TestClient(create_app(app))
        resp = api_client.post("/requests/req_missing/cancel")
        assert resp.status_code == 404

        import time

        req_id = "req_timer_test"
        Writer(app.store, "s_timer").emit(
            EventType.RUN_STARTED,
            {"run_id": req_id, "text": "t", "kind": "request", "env": {}},
        )
        Writer(app.store, "s_timer").emit(
            EventType.PLAN_FROZEN,
            {"plan": {"version": 1, "steps": []}, "version": 1, "plan_hash": "h0"},
            run_id=req_id,
        )
        Writer(app.store, "s_timer").emit(
            EventType.APPROVAL_REQUESTED,
            {
                "run_id": req_id,
                "token": "tok_1",
                "step_id": "t1",
                "payload_hash": "h1",
                "expires_at": time.time() + 30.0,
            },
        )
        view = app.pipeline._view(req_id)  # noqa: SLF001
        app.pipeline._schedule_approval_timeout(req_id, view)  # noqa: SLF001
        assert req_id in app.pipeline._approval_timers  # noqa: SLF001
        app.pipeline.cancel(req_id, "done")
        assert req_id not in app.pipeline._approval_timers  # noqa: SLF001
    finally:
        app.close()
