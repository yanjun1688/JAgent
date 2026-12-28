"""综合端到端 E2E 测试：覆盖 SSE 流式对话、澄清续聊、审批、自动升级多轮、重规划与领域 CRUD。"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from jagent.pes.model import ScriptedModel
from jagent.pes.types import CommitmentPolicy
from jagent.pes.wiring import build_pes, create_app


def _parse_sse(raw: str) -> list[tuple[str, dict[str, Any]]]:
    frames: list[tuple[str, dict[str, Any]]] = []
    event_name = ""
    data_lines: list[str] = []
    for line in raw.splitlines():
        if not line:
            if data_lines:
                payload = json.loads("\n".join(data_lines))
                frames.append((event_name or "message", payload))
            event_name = ""
            data_lines = []
        elif line.startswith("event:"):
            event_name = line.partition(":")[2].strip()
        elif line.startswith("data:"):
            data_lines.append(line.partition(":")[2].strip())
    if data_lines:
        frames.append((event_name or "message", json.loads("\n".join(data_lines))))
    return frames


def test_e2e_chat_stream_sse_and_observability_views(tmp_path: Path, monkeypatch: object) -> None:
    assert hasattr(monkeypatch, "setenv")
    monkeypatch.setenv("JAGENT_PLANNING_STRUCTURED", "0")  # type: ignore[operator]
    ws = tmp_path / "ws" / "sessions" / "s_e2e_sse"
    ws.mkdir(parents=True)
    (ws / "hello.txt").write_text("E2E_SSE_OK", encoding="utf-8")

    model = ScriptedModel(
        [
            {
                "kind": "plan",
                "rationale": "读取 hello.txt",
                "tasks": [{"key": "t1", "capability": "fs_read", "args": {"path": "hello.txt"}, "depends_on": []}],
            },
            "已读取 hello.txt，内容为 E2E_SSE_OK。",
        ]
    )
    app = build_pes(tmp_path, model=model, with_mcp=False)
    try:
        client = TestClient(create_app(app))
        resp = client.post(
            "/chat/stream",
            json={"text": "读取 hello.txt", "session_id": "s_e2e_sse", "mode": "auto"},
        )
        assert resp.status_code == 200
        frames = _parse_sse(resp.text)
        names = [name for name, _ in frames]
        assert "reply" in names
        assert "done" in names
        reply = next(payload for name, payload in frames if name == "reply")
        run_id = reply["run_id"]
        assert "E2E_SSE_OK" in reply["message"]

        assert client.get("/api/sessions").status_code == 200
        msgs = client.get("/api/sessions/s_e2e_sse/messages").json()["messages"]
        assert [m["role"] for m in msgs] == ["user", "agent"]

        assert client.get(f"/runs/{run_id}").json()["status"] == "completed"
        assert client.get(f"/api/runs/{run_id}/console").status_code == 200
        verify = client.get(f"/api/runs/{run_id}/verify").json()
        assert verify["consistent"] is True
        assert client.get(f"/api/runs/{run_id}/export").status_code == 200
    finally:
        app.close()


def test_e2e_clarify_then_answer_resumes_same_session(tmp_path: Path, monkeypatch: object) -> None:
    assert hasattr(monkeypatch, "setenv")
    monkeypatch.setenv("JAGENT_PLANNING_STRUCTURED", "0")  # type: ignore[operator]
    ws = tmp_path / "ws" / "sessions" / "s_e2e_clarify"
    ws.mkdir(parents=True)
    (ws / "target.txt").write_text("CLARIFY_TARGET_DATA", encoding="utf-8")

    model = ScriptedModel(
        [
            {"kind": "clarify", "question": "请问你要读取哪个文件？", "options": ["target.txt"]},
            {
                "kind": "plan",
                "rationale": "用户已指定 target.txt",
                "tasks": [{"key": "t1", "capability": "fs_read", "args": {"path": "target.txt"}, "depends_on": []}],
            },
            "已读取 target.txt：CLARIFY_TARGET_DATA。",
        ]
    )
    app = build_pes(tmp_path, model=model, with_mcp=False)
    try:
        client = TestClient(create_app(app))
        r1 = client.post("/chat", json={"text": "帮我读个文件", "session_id": "s_e2e_clarify"})
        assert r1.status_code == 200
        d1 = r1.json()
        assert d1["status"] == "needs_input"
        assert "哪个文件" in d1["message"]

        r2 = client.post("/chat", json={"text": "target.txt", "session_id": "s_e2e_clarify"})
        assert r2.status_code == 200
        d2 = r2.json()
        assert d2["status"] == "answered"
        assert "CLARIFY_TARGET_DATA" in d2["message"]
    finally:
        app.close()


def test_e2e_approval_approve_and_reject_flows(tmp_path: Path, monkeypatch: object) -> None:
    assert hasattr(monkeypatch, "setenv")
    monkeypatch.setenv("JAGENT_PLANNING_STRUCTURED", "0")  # type: ignore[operator]
    ws1 = tmp_path / "ws" / "sessions" / "s_e2e_appr1"
    ws2 = tmp_path / "ws" / "sessions" / "s_e2e_appr2"
    ws1.mkdir(parents=True)
    ws2.mkdir(parents=True)
    victim = ws1 / "temp.txt"
    keeper = ws2 / "keep.txt"
    victim.write_text("delete me", encoding="utf-8")
    keeper.write_text("keep me", encoding="utf-8")

    model = ScriptedModel(
        [
            {
                "kind": "plan",
                "rationale": "删除 temp.txt",
                "tasks": [{"key": "t1", "capability": "fs_delete", "args": {"path": "temp.txt"}, "depends_on": []}],
            },
            "已删除 temp.txt。",
            {
                "kind": "plan",
                "rationale": "删除 keep.txt",
                "tasks": [{"key": "t1", "capability": "fs_delete", "args": {"path": "keep.txt"}, "depends_on": []}],
            },
        ]
    )
    app = build_pes(tmp_path, model=model, with_mcp=False)
    try:
        client = TestClient(create_app(app))
        r1 = client.post("/chat", json={"text": "删掉 temp.txt", "session_id": "s_e2e_appr1"}).json()
        assert r1["status"] == "waiting_human"
        run1 = r1["run_id"]
        d1 = client.post(f"/runs/{run1}/decision", json={"decision": "approve"}).json()
        assert d1["status"] == "answered"
        assert not victim.exists()

        r2 = client.post("/chat", json={"text": "删掉 keep.txt", "session_id": "s_e2e_appr2"}).json()
        assert r2["status"] == "waiting_human"
        run2 = r2["run_id"]
        d2 = client.post(f"/runs/{run2}/decision", json={"decision": "reject"}).json()
        assert d2["status"] == "failed"
        assert d2.get("error_code")
        assert client.get(f"/runs/{run2}").json()["status"] == "failed"
        assert keeper.exists()
    finally:
        app.close()


def test_e2e_auto_upgrade_multi_epoch_and_session_folding(tmp_path: Path, monkeypatch: object) -> None:
    assert hasattr(monkeypatch, "setenv")
    monkeypatch.setenv("JAGENT_PLANNING_STRUCTURED", "0")  # type: ignore[operator]
    ws = tmp_path / "ws" / "sessions" / "s_e2e_multi"
    ws.mkdir(parents=True)
    (ws / "step1.txt").write_text("NEXT=step2.txt", encoding="utf-8")
    (ws / "step2.txt").write_text("FINAL_E2E_RESULT", encoding="utf-8")

    model = ScriptedModel(
        [
            # Epoch 1 plan (needs_more_epochs=True) + summary
            {
                "kind": "plan",
                "needs_more_epochs": True,
                "rationale": "先读 step1.txt 确认下一步文件",
                "tasks": [{"key": "t1", "capability": "fs_read", "args": {"path": "step1.txt"}, "depends_on": []}],
            },
            "第 1 阶段已读取 step1.txt，下一步需读取 step2.txt。",
            # Epoch 1 升级后由 JobRunner 决策是否继续
            {"decision": "continue", "reason": "需要读取 step2.txt", "evidence_refs": ["step:t1"], "next_focus": "读取 step2.txt"},
            # Epoch 2 plan + summary + decider done
            {
                "kind": "plan",
                "needs_more_epochs": False,
                "rationale": "读取 step2.txt 完成目标",
                "tasks": [{"key": "t1", "capability": "fs_read", "args": {"path": "step2.txt"}, "depends_on": []}],
            },
            "第 2 阶段已获取 FINAL_E2E_RESULT。",
            {"decision": "done", "reason": "目标已完成", "evidence_refs": ["step:t1"]},
        ]
    )
    app = build_pes(tmp_path, model=model, with_mcp=False)
    try:
        client = TestClient(create_app(app))
        resp = client.post(
            "/chat/stream",
            json={"text": "分阶段读取 step1 和 step2", "session_id": "s_e2e_multi", "mode": "auto"},
        )
        assert resp.status_code == 200
        frames = _parse_sse(resp.text)
        assert any(name == "job_started" for name, _ in frames)
        reply = next(payload for name, payload in frames if name == "reply")
        assert reply["mode"] == "multi"

        sessions = client.get("/api/sessions").json()["sessions"]
        sids = [s["session_id"] for s in sessions]
        assert "s_e2e_multi" in sids
        assert not any(sid.startswith("job:") for sid in sids)

        msgs = client.get("/api/sessions/s_e2e_multi/messages").json()["messages"]
        assert len([m for m in msgs if m["role"] == "user"]) == 1
        assert len([m for m in msgs if m["role"] == "agent"]) == 2
    finally:
        app.close()


def test_e2e_replan_context_and_partial_failure_salvage(tmp_path: Path, monkeypatch: object) -> None:
    assert hasattr(monkeypatch, "setenv")
    monkeypatch.setenv("JAGENT_PLANNING_STRUCTURED", "0")  # type: ignore[operator]
    ws = tmp_path / "ws" / "sessions" / "s_e2e_salvage"
    ws.mkdir(parents=True)
    (ws / "good.txt").write_text("SALVAGE_OK_DATA", encoding="utf-8")

    model = ScriptedModel(
        [
            {
                "kind": "plan",
                "rationale": "读 good 与 missing",
                "tasks": [
                    {"key": "t1", "capability": "fs_read", "args": {"path": "good.txt"}, "depends_on": []},
                    {"key": "t2", "capability": "fs_read", "args": {"path": "missing.txt"}, "depends_on": ["t1"]},
                ],
            },
            "已保留 good.txt 数据 SALVAGE_OK_DATA，missing.txt 缺失。",
        ]
    )
    app = build_pes(tmp_path, model=model, with_mcp=False, policy=CommitmentPolicy(max_revisions=0))
    try:
        client = TestClient(create_app(app))
        r = client.post("/chat", json={"text": "读文件", "session_id": "s_e2e_salvage"}).json()
        assert r["status"] == "failed"
        assert r.get("error_code")
        rv = client.get(f"/runs/{r['run_id']}").json()
        assert rv["status"] == "failed"
        assert "SALVAGE_OK_DATA" in rv["summary"]
    finally:
        app.close()


def test_e2e_domain_apis_skills_memory_credentials_analytics(tmp_path: Path) -> None:
    app = build_pes(tmp_path, model=ScriptedModel([]), with_mcp=False)
    try:
        client = TestClient(create_app(app))
        assert client.get("/healthz").json()["ok"] is True
        assert client.get("/api/environments").status_code == 200
        assert client.get("/api/analytics/activity").status_code == 200
        assert client.get("/api/analytics/evals").status_code == 200

        # Credentials CRUD + redaction
        c_resp = client.put(
            "/api/credentials/e2e_api",
            json={"scheme": "bearer", "secret": "sk-super-secret-12345"},
        )
        assert c_resp.status_code == 200
        creds = client.get("/api/credentials").json()
        assert "sk-super-secret-12345" not in json.dumps(creds)

        # User Memory CRUD
        m_resp = client.post(
            "/api/memory",
            json={"kind": "semantic", "content": "偏好表格输出", "tags": ["format"]},
        )
        assert m_resp.status_code == 201
        mem_id = m_resp.json()["id"]
        assert any(item["id"] == mem_id for item in client.get("/api/memory").json()["items"])
        assert client.delete(f"/api/memory/{mem_id}").status_code == 200

        # Skills CRUD
        s_resp = client.post(
            "/api/skills",
            json={
                "name": "e2e-skill",
                "title": "E2E Skill",
                "description": "desc",
                "triggers": ["e2e"],
                "instructions": "step 1",
            },
        )
        assert s_resp.status_code == 201
        skill_id = s_resp.json()["id"]
        assert client.delete(f"/api/skills/{skill_id}").status_code == 200
    finally:
        app.close()


def test_e2e_api_error_boundaries_and_404_handling(tmp_path: Path) -> None:
    app = build_pes(tmp_path, model=ScriptedModel([]), with_mcp=False)
    try:
        client = TestClient(create_app(app))
        assert client.post("/chat", json={"text": "   ", "session_id": "s_bad"}).status_code == 400
        assert (
            client.post(
                "/api/environments",
                json={"env_id": "bad_env", "base_url": "ftp://bad.example.com"},
            ).status_code
            == 400
        )
        assert client.get("/runs/req_does_not_exist").status_code == 404
        assert client.post("/runs/req_does_not_exist/cancel").status_code == 404
        assert client.get("/jobs/job_does_not_exist").status_code == 404
        assert client.get("/api/nonexistent_endpoint").status_code == 404
    finally:
        app.close()


def test_list_jobs_reads_store_only_once(tmp_path: Path, monkeypatch: object) -> None:
    from jagent.pes.job_runner import JobSpec

    app = build_pes(tmp_path, model=ScriptedModel([]), with_mcp=False)
    try:
        assert app.jobs is not None
        for idx in range(5):
            app.jobs.create(JobSpec(goal=f"Job {idx}"))
        read_count = 0
        orig_read = app.store.read

        def _counting_read(**kwargs: Any) -> Any:
            nonlocal read_count
            read_count += 1
            return orig_read(**kwargs)

        assert hasattr(monkeypatch, "setattr")
        monkeypatch.setattr(app.store, "read", _counting_read)  # type: ignore[operator]
        jobs = app.jobs.list_jobs(limit=30)
        assert len(jobs) == 5
        assert read_count == 1
    finally:
        app.close()
