"""TDD：Planner 自主决策多阶段升级（needs_more_epochs）与同一会话无缝衔接。"""

from __future__ import annotations

import json
from pathlib import Path

from fastapi.testclient import TestClient

from jagent.pes.job_runner import JobSpec
from jagent.pes.model import ScriptedModel
from jagent.pes.wiring import build_pes, create_app


def _plan_write(path: str, content: str, *, needs_more_epochs: bool = False) -> dict:
    return {
        "kind": "plan",
        "needs_more_epochs": needs_more_epochs,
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


def _plan_read(path: str, *, needs_more_epochs: bool = False) -> dict:
    return {
        "kind": "plan",
        "needs_more_epochs": needs_more_epochs,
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
        resp = client.post("/chat", json={"text": "读取 shared_note.txt", "session_id": "s_unified"})
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert body["status"] == "answered"
        assert body["mode"] == "single"
        assert "hello-from-job" in body["message"]
    finally:
        app.close()


def test_chat_auto_escalates_when_planner_declares_needs_more_epochs(tmp_path: Path) -> None:
    model = ScriptedModel(
        [
            # Epoch 1 (Planner 声明 needs_more_epochs=True)
            _plan_write("stage1.txt", "from-stage-1", needs_more_epochs=True),
            _summary("第 1 阶段已写入 stage1.txt"),
            # Decider 决定进入第 2 阶段
            {"decision": "continue", "reason": "需要读取并核验 stage1.txt", "next_focus": "读取 stage1.txt"},
            # Epoch 2
            _plan_read("stage1.txt", needs_more_epochs=False),
            _summary("第 2 阶段读到 from-stage-1"),
            # Decider 完成
            {"decision": "done", "reason": "两阶段全部完成，读到 from-stage-1", "evidence_refs": ["step:t1"]},
        ]
    )
    app = build_pes(tmp_path, model=model, with_mcp=False)
    try:
        client = TestClient(create_app(app))
        r1 = client.post("/chat", json={"text": "先写再读", "session_id": "s_auto_esc"})
        assert r1.status_code == 200, r1.text
        b1 = r1.json()
        assert b1["status"] == "answered"
        assert b1["mode"] == "multi"
        assert b1["job_id"].startswith("job_")
        assert b1["job"]["epochs_used"] == 2
        assert "from-stage-1" in b1["message"]
    finally:
        app.close()


def test_chat_stream_auto_escalates_seamlessly_and_streams_epoch_2(tmp_path: Path) -> None:
    model = ScriptedModel(
        [
            # Stage 1: needs_more_epochs=True
            _plan_write("stream.txt", "stage1-val", needs_more_epochs=True),
            _summary("阶段 1 已写入 stream.txt"),
            {"decision": "continue", "reason": "继续第 2 阶段读取", "next_focus": "读 stream.txt"},
            # Stage 2
            _plan_read("stream.txt", needs_more_epochs=False),
            _summary("阶段 2 读到 stage1-val"),
            {"decision": "done", "reason": "全部完成", "evidence_refs": ["step:t1"]},
            # 后续同会话追问（needs_more_epochs=False -> 不进 Job，零 Decider 调用）
            _plan_read("stream.txt", needs_more_epochs=False),
            _summary("同会话再次读到 stage1-val"),
        ]
    )
    app = build_pes(tmp_path, model=model, with_mcp=False)
    try:
        client = TestClient(create_app(app))
        with client.stream(
            "POST",
            "/chat/stream",
            json={"text": "分阶段写并读 stream.txt", "session_id": "s_u2"},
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
        epochs = [data["epoch"] for name, data in events if name == "epoch"]
        assert 2 in epochs
        assert "decision" in names
        assert "delta" in names
        reply_payload = next(data for name, data in events if name == "reply")
        assert reply_payload["mode"] == "multi"
        assert reply_payload["job_id"].startswith("job_")
        assert "stage1-val" in reply_payload["message"]

        # 下一句简单追问保持单阶段（不触发 Job）
        r_follow = client.post("/chat", json={"text": "再读一次 stream.txt", "session_id": "s_u2"})
        assert r_follow.status_code == 200
        b_follow = r_follow.json()
        assert b_follow["mode"] == "single"
        assert "job_id" not in b_follow
        assert "stage1-val" in b_follow["message"]
    finally:
        app.close()
