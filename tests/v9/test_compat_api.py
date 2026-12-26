"""兼容层回归：前端依赖的 HTTP 形状必须一直成立。

这些断言对应 `ui-admin/` 真实读取的字段（见 `src/jagent/pes/compat.py` 顶部说明）。
形状一破，页面就白屏——所以钉在测试里，而不是靠手动点。
"""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from jagent.pes.model import ScriptedModel
from jagent.pes.wiring import build_pes, create_app

PLAN = {
    "kind": "plan",
    "rationale": "写入后删除",
    "tasks": [
        {"key": "t1", "capability": "fs_write", "args": {"path": "demo.txt", "content": "hi"}, "depends_on": []},
        {"key": "t2", "capability": "fs_delete", "args": {"path": "demo.txt"}, "depends_on": ["t1"]},
    ],
}
SUMMARY = {
    "conclusion": "写入并在批准后删除。",
    "reasons": [
        {"text": "写入通过", "kind": "sourced", "ref": "step:t1"},
        {"text": "删除通过", "kind": "sourced", "ref": "step:t2"},
    ],
}


@pytest.fixture
def client(tmp_path: Path) -> TestClient:
    app = build_pes(tmp_path, model=ScriptedModel([PLAN, SUMMARY]), with_mcp=False)
    try:
        yield TestClient(create_app(app))
    finally:
        app.close()


def _start(client: TestClient) -> tuple[str, dict]:
    reply = client.post("/chat", json={"text": "写 demo.txt 然后删掉", "session_id": "s1"}).json()
    return reply["run_id"], reply


def test_chat_returns_frontend_shape(client: TestClient) -> None:
    _, reply = _start(client)
    assert reply["status"] == "waiting_human"
    assert reply["session_id"] == "s1"
    assert reply["approval"]["step_id"] == "t2"
    assert reply["delivery"]["facts"]
    assert reply["result"]["verification"]["contract"] >= 1


def test_decision_without_approval_id(client: TestClient) -> None:
    """前端只传 {decision, comment}；approval_id 由后端解析。"""
    run_id, _ = _start(client)
    response = client.post(f"/runs/{run_id}/decision", json={"decision": "approve", "comment": ""})
    assert response.status_code == 200, response.text
    assert response.json()["status"] == "answered"


def test_run_view_console_verify_export(client: TestClient) -> None:
    run_id, _ = _start(client)
    client.post(f"/runs/{run_id}/decision", json={"decision": "approve", "comment": ""})

    view = client.get(f"/runs/{run_id}").json()
    assert view["status"] == "completed"
    assert {step["id"] for step in view["steps"]} == {"t1", "t2"}
    assert view["verification"]["contract"] >= 1
    assert view["needs_human"] is False

    console = client.get(f"/api/runs/{run_id}/console").json()
    assert [phase["id"] for phase in console["loop"]["phases"]] == ["planning", "executing", "summarizing"]
    assert console["flow"]["rows"] and console["flow"]["rows"][0]["seq"] > 0
    assert console["terminal"]["status"] == "completed"
    assert console["loop"]["settled"] == 2
    cost = console["cost"]
    assert cost["calls"] >= 2, cost
    assert cost["budget"], cost

    control = console.get("control") or {}
    assert set(control) >= {
        "stages",
        "models_by_stage",
        "revisions",
        "decisions",
        "writebacks",
        "plan_attempts",
        "degraded",
    }, control
    # 控制面必须能回答"执行阶段调了几次模型"——PES 的核心承诺
    assert control["models_by_stage"].get("executing", 0) == 0, control["models_by_stage"]
    assert control["stages"].get("planning", {}).get("duration_ms") is not None
    assert control["writebacks"], "有副作用的计划必须留下写回"

    verify = client.get(f"/api/runs/{run_id}/verify").json()
    assert verify["consistent"] is True
    assert verify["problems"] == []
    assert verify["claimed"]["verdict"] == "completed"

    export = client.get(f"/api/runs/{run_id}/export").json()
    assert "## 结论" in export["one_pager"]


def test_sessions_and_messages(client: TestClient) -> None:
    run_id, _ = _start(client)
    client.post(f"/runs/{run_id}/decision", json={"decision": "approve", "comment": ""})

    runs = client.get("/api/runs").json()["runs"]
    assert any(row["run_id"] == run_id for row in runs)

    sessions = client.get("/api/sessions").json()["sessions"]
    assert any(row["session_id"] == "s1" for row in sessions)

    messages = client.get("/api/sessions/s1/messages").json()["messages"]
    assert [item["role"] for item in messages] == ["user", "agent"]


def test_logs_and_skills(client: TestClient) -> None:
    body = client.get("/api/logs").json()
    assert set(body) == {"logs", "next"}
    skills_body = client.get("/api/skills").json()
    assert isinstance(skills_body.get("items"), list) and len(skills_body["items"]) >= 2


def test_environments_are_mcp_servers(client: TestClient) -> None:
    """环境 = MCP 服务 + 凭据：读接口不出凭据，改配置要能落盘并生效。"""
    page = client.get("/api/environments").json()
    assert page["environments"], "应当从 config/mcp.toml 播种出 MCP 服务"
    row = page["environments"][0]
    assert set(row) >= {"env_id", "name", "base_url", "auth", "status"}
    # 已废弃的 V8 字段不再出现：PES 没有 per-env 头与自签开关，留着就是"看似可配实际无效"。
    assert "headers" not in row and "tls_allow_self_signed" not in row, row
    assert row["auth"]["value"] in ("", "***"), "凭据只允许掩码或空"

    created = client.post(
        "/api/environments",
        json={
            "env_id": "smoke_env",
            "name": "smoke_env",
            "base_url": "https://example.invalid/mcp",
            # 旧前端仍会带这两个字段：必须静默忽略，而不是 422。
            "headers": {"X-Legacy": "1"},
            "tls_allow_self_signed": True,
        },
    )
    assert created.json() == {"status": "ok"}
    names = [item["env_id"] for item in client.get("/api/environments").json()["environments"]]
    assert "smoke_env" in names

    assert client.delete("/api/environments/smoke_env").json() == {"status": "ok"}
    names = [item["env_id"] for item in client.get("/api/environments").json()["environments"]]
    assert "smoke_env" not in names

    assert client.post("/api/environments/deactivate").json() == {"status": "ok"}
    disabled = client.get("/api/environments").json()
    assert all(item["status"] == "disabled" for item in disabled["environments"])
    assert disabled["active"] is None


def test_knowledge_is_capability_catalog(client: TestClient) -> None:
    """知识 = 能力清单：索引是 markdown，章节按 Provider 分。"""
    page = client.get("/api/knowledge").json()
    assert "能力清单" in page["index"]
    assert "local" in page["chapters"]

    chapter = client.get("/api/knowledge/capabilities/local").json()
    assert chapter["file"] == "local"
    assert "fs_write" in chapter["content"]

    coverage = client.get("/api/knowledge/coverage").json()
    assert coverage["known"] and coverage["unexplored"] == coverage["known"]


def test_spa_serving_and_deep_link(client: TestClient) -> None:
    """构建产物在时：`/` 与深链给 HTML，同一路径的 JSON 请求仍给 JSON。"""
    index = Path(__file__).resolve().parents[2] / "ui-admin" / "dist" / "index.html"
    if not index.is_file():
        pytest.skip("ui-admin/dist 未构建")

    page = client.get("/", headers={"accept": "text/html"})
    assert page.status_code == 200 and "text/html" in page.headers["content-type"]

    run_id, _ = _start(client)
    deep = client.get(f"/runs/{run_id}", headers={"accept": "text/html"})
    assert "text/html" in deep.headers["content-type"]

    api = client.get(f"/runs/{run_id}", headers={"accept": "application/json"})
    assert api.headers["content-type"].startswith("application/json")


def test_unknown_api_path_is_404_not_spa(client: TestClient) -> None:
    """API 前缀未命中必须 404；否则前端拼错接口会静默拿到 200 HTML（B4）。"""
    assert client.get("/api/nope").status_code == 404
    assert client.get("/requests/x/artifacts/y").status_code == 404


def test_projection_terminal_is_sticky() -> None:
    """终态之后到达的事件不得把状态翻回 running（B2 的显示面）。"""
    from jagent.pes.contracts import Event, EventType
    from jagent.pes.projection import project

    def ev(seq: int, kind: EventType, payload: dict) -> Event:
        return Event(
            event_id=f"e{seq}",
            seq=seq,
            type=kind,
            payload=payload,
            session_id="s",
            step_id=None,
            at=float(seq),
        )

    events = [
        ev(1, EventType.RUN_STARTED, {"run_id": "r1"}),
        ev(2, EventType.RUN_CANCELLED, {"run_id": "r1", "reason": "user cancelled"}),
        ev(3, EventType.PLAN_FROZEN, {"run_id": "r1", "plan": {"steps": []}, "plan_hash": "x", "version": 1}),
    ]
    view = project(events)
    assert view.status == "cancelled"
    assert view.plan_version == 0
