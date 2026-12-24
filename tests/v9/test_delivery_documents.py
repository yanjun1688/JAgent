"""Full-file delivery: fs.read text follows the reply without asking the model to retype it."""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from jagent.pes.contracts import EventType
from jagent.pes.model import ScriptedModel
from jagent.pes.wiring import build_pes, create_app


def _read_plan(*, max_lines: int | None = None) -> dict:
    args: dict = {"path": "report.md"}
    if max_lines is not None:
        args["max_lines"] = max_lines
    return {
        "kind": "plan",
        "rationale": "读取用户指定的报告全文",
        "tasks": [{"key": "t1", "capability": "fs_read", "args": args, "depends_on": []}],
    }


def _summary() -> dict:
    return {
        "conclusion": "已读取 report.md；完整正文随本次回复附上。",
        "reasons": [{"text": "fs.read 成功返回文件内容", "kind": "sourced", "ref": "step:t1"}],
    }


def test_chat_reply_carries_full_read_content_and_history_keeps_it(tmp_path: Path) -> None:
    rows = "\n".join(f"| {i} | GET | /api/items/{i:04d} | 接口 {i} |" for i in range(900))
    content = "# 接口清单\n\n| ID | 方法 | 路径 | 名称 |\n|---|---|---|---|\n" + rows + "\n"
    assert len(content.encode("utf-8")) > 20_000  # larger than event observation clipping
    ws = tmp_path / "ws" / "sessions" / "s_full_doc"
    ws.mkdir(parents=True)
    (ws / "report.md").write_text(content, encoding="utf-8")

    app = build_pes(tmp_path, model=ScriptedModel([_read_plan(), _summary()]), with_mcp=False)
    try:
        client = TestClient(create_app(app))
        reply = client.post("/chat", json={"text": "把 report.md 全文发给我", "session_id": "s_full_doc"}).json()

        assert reply["status"] == "answered", reply
        documents = reply["delivery"]["documents"]
        assert len(documents) == 1
        assert documents[0]["path"] == "report.md"
        assert documents[0]["content"] == content
        assert documents[0]["bytes"] == len(content.encode("utf-8"))
        assert documents[0]["language"] == "markdown"
        assert documents[0]["mime"].startswith("text/markdown")
        assert documents[0]["truncated"] is False

        events = app.store.read(run_id=reply["run_id"])
        finished = next(event for event in events if event.type is EventType.STEP_FINISHED)
        # The event observation is deliberately clipped; delivery must use the full artifact.
        assert len(finished.payload["observations"]["content"]) < len(content)
        rendered = next(event for event in events if event.type is EventType.SUMMARY_RENDERED)
        assert rendered.payload["documents"][0]["content"] == content

        history = client.get("/api/sessions/s_full_doc/messages").json()["messages"]
        agent = next(message for message in history if message["role"] == "agent")
        assert agent["documents"][0]["content"] == content
    finally:
        app.close()


def test_partial_read_is_marked_truncated(tmp_path: Path) -> None:
    content = "# 接口清单\n\nfirst line\nsecond line\nthird line\n"
    ws = tmp_path / "ws" / "sessions" / "s_partial_doc"
    ws.mkdir(parents=True)
    (ws / "report.md").write_text(content, encoding="utf-8")

    app = build_pes(tmp_path, model=ScriptedModel([_read_plan(max_lines=3), _summary()]), with_mcp=False)
    try:
        client = TestClient(create_app(app))
        reply = client.post("/chat", json={"text": "读取前两行", "session_id": "s_partial_doc"}).json()
        document = reply["delivery"]["documents"][0]
        assert document["content"] == "# 接口清单\n\nfirst line\n"
        assert document["truncated"] is True
        assert document["bytes"] == len(document["content"].encode("utf-8"))
    finally:
        app.close()


def test_documents_expose_json_and_code_formats(tmp_path: Path) -> None:
    ws = tmp_path / "ws" / "sessions" / "s_formats"
    ws.mkdir(parents=True)
    (ws / "result.json").write_text('{"ok": true}', encoding="utf-8")
    (ws / "script.py").write_text("print('ok')\n", encoding="utf-8")
    plan = {
        "kind": "plan",
        "rationale": "查看 JSON 结果和 Python 源码",
        "tasks": [
            {"key": "t1", "capability": "fs_read", "args": {"path": "result.json"}, "depends_on": []},
            {"key": "t2", "capability": "fs_read", "args": {"path": "script.py"}, "depends_on": []},
        ],
    }

    app = build_pes(tmp_path, model=ScriptedModel([plan, _summary()]), with_mcp=False)
    try:
        client = TestClient(create_app(app))
        reply = client.post("/chat", json={"text": "展示这两个文件的全文", "session_id": "s_formats"}).json()
        documents = {item["path"]: item for item in reply["delivery"]["documents"]}
        assert documents["result.json"]["language"] == "json"
        assert documents["result.json"]["mime"] == "application/json"
        assert documents["script.py"]["language"] == "python"
        assert documents["script.py"]["content"] == "print('ok')\n"
    finally:
        app.close()
