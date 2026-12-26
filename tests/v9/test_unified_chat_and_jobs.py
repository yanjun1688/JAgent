"""TDD：统一单轮对话与多轮 Job 执行链路（自动路由、共享工作区、统一流式 SSE）。"""

from __future__ import annotations

import json
from pathlib import Path

from fastapi.testclient import TestClient

from jagent.pes.chat_stream import should_use_multi_epoch
from jagent.pes.job_runner import JobSpec
from jagent.pes.model import ScriptedModel
from jagent.pes.wiring import build_pes, create_app


def _plan_write(path: str, content: str) -> dict:
    return {
        "kind": "plan",
        "rationale": f"写文件 {path}",
        "tasks": [
            {
                "key": "t1",
                "capability": "fs_write",
                "args": {"path": path, "content": content},
                "depends_on": [],
            }
        ],
    }


def _plan_read(path: str) -> dict:
    return {
        "kind": "plan",
        "rationale": f"读文件 {path}",
        "tasks": [
            {
                "key": "t1",
                "capability": "fs_read",
                "args": {"path": path},
                "depends_on": [],
            }
        ],
    }


def _summary(text: str, ref: str = "step:t1") -> dict:
    return {
        "conclusion": text,
        "reasons": [{"text": text, "kind": "sourced", "ref": ref}],
    }


def test_should_use_multi_epoch_routing_rules() -> None:
    assert should_use_multi_epoch("查贵州茅台代码", mode="single") is False
    assert should_use_multi_epoch("查贵州茅台代码", mode="multi") is True
    assert should_use_multi_epoch("1. 查代码\n2. 算涨跌幅\n3. 写报告", mode="multi", has_pending=True) is False

    # auto 模式：简单查询走单轮，显式多轮或长分步复杂目标自动升格多轮
    assert should_use_multi_epoch("查贵州茅台代码", mode="auto") is False
    assert should_use_multi_epoch("请用多轮方式帮我整理比亚迪报告", mode="auto") is True
    long_steps = "帮我完成以下复杂对比分析任务：\n1. 查询两只股票准确代码\n2. 拉取近20日行情数据\n3. 写入完整报告并核验"
    assert should_use_multi_epoch(long_steps, mode="auto") is True


def test_job_spec_shares_parent_session_workspace(tmp_path: Path) -> None:
    model = ScriptedModel(
        [
            _plan_write("shared_note.txt", "hello-from-job"),
            _summary("已写入 shared_note.txt"),
            {"decision": "done", "reason": "任务完成：已写入 shared_note.txt", "evidence_refs": ["step:t1"]},
            _plan_read("shared_note.txt"),
            _summary("读到内容 hello-from-job"),
        ]
    )
    app = build_pes(tmp_path, model=model, with_mcp=False)
    try:
        view = app.jobs.submit(
            JobSpec(
                goal="写入 shared_note.txt",
                max_epochs=2,
                session_id="s_unified",
                workspace_rel="ws/sessions/s_unified",
            )
        )
        assert view.status == "completed"
        assert (tmp_path / "ws" / "sessions" / "s_unified" / "shared_note.txt").read_text(encoding="utf-8") == (
            "hello-from-job"
        )

        client = TestClient(create_app(app))
        resp = client.post(
            "/chat",
            json={"text": "读取 shared_note.txt", "session_id": "s_unified", "mode": "single"},
        )
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert body["status"] == "answered"
        assert body["mode"] == "single"
        assert "hello-from-job" in body["message"]
    finally:
        app.close()


def test_chat_endpoint_auto_routes_single_and_multi_in_same_session(tmp_path: Path) -> None:
    model = ScriptedModel(
        [
            # 第1句：single
            _plan_write("a.txt", "v1"),
            _summary("单轮已写入 a.txt"),
            # 第2句：multi
            _plan_read("a.txt"),
            _summary("多轮读到 a.txt=v1"),
            {"decision": "done", "reason": "多轮核验完成：a.txt=v1", "evidence_refs": ["step:t1"]},
        ]
    )
    app = build_pes(tmp_path, model=model, with_mcp=False)
    try:
        client = TestClient(create_app(app))
        r1 = client.post("/chat", json={"text": "写 a.txt", "session_id": "s_u1", "mode": "single"})
        assert r1.status_code == 200, r1.text
        b1 = r1.json()
        assert b1["status"] == "answered"
        assert b1["mode"] == "single"

        r2 = client.post("/chat", json={"text": "核验 a.txt", "session_id": "s_u1", "mode": "multi"})
        assert r2.status_code == 200, r2.text
        b2 = r2.json()
        assert b2["status"] == "answered"
        assert b2["mode"] == "multi"
        assert b2["job_id"].startswith("job_")
        assert "v1" in b2["message"]
    finally:
        app.close()


def test_chat_stream_streams_multi_epoch_job_events_and_final_reply(tmp_path: Path) -> None:
    model = ScriptedModel(
        [
            _plan_write("stream.txt", "ok"),
            _summary("已写入 stream.txt"),
            {"decision": "done", "reason": "流式多轮完成", "evidence_refs": ["step:t1"]},
        ]
    )
    app = build_pes(tmp_path, model=model, with_mcp=False)
    try:
        client = TestClient(create_app(app))
        with client.stream(
            "POST",
            "/chat/stream",
            json={"text": "多轮写 stream.txt", "session_id": "s_u2", "mode": "multi", "max_epochs": 2},
        ) as resp:
            assert resp.status_code == 200
            raw_lines = [line for line in resp.iter_lines() if line]

        events: list[tuple[str, dict]] = []
        cur_evt = ""
        for line in raw_lines:
            if line.startswith("event:"):
                cur_evt = line[6:].strip()
            elif line.startswith("data:"):
                events.append((cur_evt, json.loads(line[5:].strip())))

        names = [name for name, _ in events]
        assert "job_started" in names
        assert "epoch" in names
        assert "stage" in names
        assert "step" in names
        assert "delta" in names
        assert "reply" in names
        reply_payload = next(data for name, data in events if name == "reply")
        assert reply_payload["mode"] == "multi"
        assert reply_payload["job_id"].startswith("job_")
        assert reply_payload["status"] == "answered"
    finally:
        app.close()
