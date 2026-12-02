"""运行台 API：拓扑静态骨架 + 单 run 视图 + 未知 run 404。

用真实装配跑一条最小 turn（fs.read 一步），事件流是真的，不是手搓响应。
"""

from __future__ import annotations

from pathlib import Path

from starlette.testclient import TestClient

from jagent.api import create_app
from jagent.contracts import IntentType, Plan, Step
from jagent.wiring import BuildOptions, build_app
from tests.support import DraftPlanner, FixedRouter


class _Model:
    def complete(self, *, system: str = "", prompt: str = "", temperature: float = 0.0):
        from jagent.ports import ModelReply

        return ModelReply(text="读完了。")


def test_console_and_topology_endpoints(tmp_path: Path) -> None:
    (tmp_path / "ws").mkdir()
    (tmp_path / "ws" / "notes.txt").write_text("hello", encoding="utf-8")
    plan = Plan(steps=(Step(id="read", tool="fs.read", args={"path": "notes.txt"}),))
    app_obj = build_app(
        tmp_path,
        options=BuildOptions(
            planner=DraftPlanner([plan]),
            router=FixedRouter(IntentType.EXECUTE),
            model=_Model(),
        ),
    )
    api = create_app(root=tmp_path, app=app_obj)
    try:
        with TestClient(api) as client:
            outcome = app_obj.session.handle_turn("读一下 notes.txt")
            assert outcome.run_id
            response = client.get(f"/api/runs/{outcome.run_id}/console")
            topology = client.get("/api/flow/topology")
            messages = client.get("/api/sessions/s_main/messages")
            missing = client.get("/api/runs/run_missing/console")
    finally:
        app_obj.close()

    assert topology.status_code == 200
    assert [group["id"] for group in topology.json()["groups"]] == ["entry", "loop", "base", "external"]

    assert response.status_code == 200
    body = response.json()
    assert body["session_id"] == "s_main"
    assert body["goal"] == "读一下 notes.txt"
    assert messages.status_code == 200
    assert any(
        message["role"] == "user" and "notes" in message["text"]
        for message in messages.json()["messages"]
    )
    assert body["loop"]["events"] >= 6
    assert body["flow"]["rows"][0]["type"] == "turn.received"
    assert body["steps"][0]["id"] == "read"
    assert body["steps"][0]["approval"] == "not_required"
    assert body["terminal"]["status"] == "completed"
    assert body["activity"]["verifier"]["seq"] > 0

    assert missing.status_code == 404
