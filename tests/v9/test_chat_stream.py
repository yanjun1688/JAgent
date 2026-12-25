"""TDD：工作台单轮对话实时 SSE 流式推送（POST /chat/stream）。"""

from __future__ import annotations

import json
from pathlib import Path

from fastapi.testclient import TestClient

from jagent.pes.model import ScriptedModel
from jagent.pes.wiring import build_pes, create_app

PLAN_LIST = {
    "kind": "plan",
    "rationale": "列出当前工作区目录",
    "tasks": [
        {
            "key": "t1",
            "capability": "fs_list",
            "args": {"path": "."},
            "depends_on": [],
            "note": "列出目录",
        }
    ],
}

SUMMARY_LIST = {
    "conclusion": "当前工作区目录为空，已完成检查。",
    "reasons": [{"text": "fs.list 返回空目录", "kind": "sourced", "ref": "step:t1"}],
}


def _parse_sse(raw: str) -> list[tuple[str, dict]]:
    frames: list[tuple[str, dict]] = []
    for block in raw.replace("\r\n", "\n").split("\n\n"):
        block = block.strip()
        if not block:
            continue
        event_name = "message"
        data_lines: list[str] = []
        for line in block.split("\n"):
            if line.startswith("event:"):
                event_name = line[6:].strip()
            elif line.startswith("data:"):
                data_lines.append(line[5:].strip())
        if data_lines:
            frames.append((event_name, json.loads("\n".join(data_lines))))
    return frames


def test_chat_stream_emits_stage_step_delta_and_reply_events(tmp_path: Path) -> None:
    """POST /chat/stream 应实时推送 stage / step / delta / reply / done 事件。"""
    app = build_pes(tmp_path, model=ScriptedModel([PLAN_LIST, SUMMARY_LIST]), with_mcp=False)
    try:
        client = TestClient(create_app(app))
        with client.stream("POST", "/chat/stream", json={"text": "列出目录", "session_id": "s_stream_1"}) as resp:
            assert resp.status_code == 200
            assert "text/event-stream" in resp.headers.get("content-type", "")
            raw = resp.read().decode("utf-8")

        frames = _parse_sse(raw)
        names = [name for name, _ in frames]
        assert "stage" in names, names
        assert "step" in names, names
        assert "delta" in names, names
        assert "reply" in names, names
        assert names[-1] == "done"

        stages = {payload.get("stage") for name, payload in frames if name == "stage"}
        assert {"planning", "executing", "summarizing"} <= stages

        steps = [payload for name, payload in frames if name == "step"]
        assert any(s.get("step_id") == "t1" and s.get("status") == "running" for s in steps)
        assert any(s.get("step_id") == "t1" and s.get("status") == "ok" for s in steps)

        deltas = "".join(payload.get("text", "") for name, payload in frames if name == "delta")
        assert SUMMARY_LIST["conclusion"] in deltas

        reply = next(payload for name, payload in frames if name == "reply")
        assert reply["status"] == "answered"
        assert reply["run_id"]
    finally:
        app.close()


def test_chat_stream_rejects_empty_text(tmp_path: Path) -> None:
    """空 text 应返回 400。"""
    app = build_pes(tmp_path, model=ScriptedModel([]), with_mcp=False)
    try:
        client = TestClient(create_app(app))
        resp = client.post("/chat/stream", json={"text": "   ", "session_id": "s_empty"})
        assert resp.status_code == 400
    finally:
        app.close()
