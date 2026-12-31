"""DSH 驱动的自然语言 AI Copilot 引擎与路由测试。"""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from jagent.pes.copilot.fs_tools import register_fs_tools
from jagent.pes.copilot.tools import CopilotToolRegistry
from jagent.pes.ports import ModelReply
from jagent.pes.wiring import build_pes, create_app


class _ScriptedCopilotModel:
    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []
        self._step = 0

    def complete(
        self,
        *,
        system: str,
        prompt: str,
        temperature: float = 0.0,
        thinking: str | None = None,
    ) -> ModelReply:
        self.calls.append({"system": system, "prompt": prompt})
        self._step += 1
        if self._step == 1:
            return ModelReply(text=json.dumps({"action": "call_tool", "tool": "ops_list_services", "args": {}}))
        if self._step == 2:
            return ModelReply(text=json.dumps({"action": "call_tool", "tool": "studio_list_projects", "args": {}}))
        return ModelReply(
            text=json.dumps({"action": "final", "reply": "已为您检查当前运维服务与 API 测试项目。"}, ensure_ascii=False)
        )


def test_copilot_tools_and_session_lifecycle(tmp_path: Path) -> None:
    app = build_pes(tmp_path, model=_ScriptedCopilotModel(), with_mcp=False)
    client = TestClient(create_app(app))

    tools = client.get("/api/copilot/tools").json()["tools"]
    names = {t["name"] for t in tools}
    assert "ops_list_services" in names
    assert "studio_start_run" in names
    assert "context_compact_session" in names

    assert client.get("/api/copilot/sessions/chat_missing").status_code == 404
    assert client.delete("/api/copilot/sessions/chat_missing").status_code == 404

    created = client.post("/api/copilot/sessions", json={"title": "巡检会话"}).json()
    sid = created["session_id"]
    assert sid.startswith("chat_")

    listed = client.get("/api/copilot/sessions").json()["sessions"]
    assert any(s["session_id"] == sid for s in listed)

    assert client.delete(f"/api/copilot/sessions/{sid}").status_code == 200
    assert client.get(f"/api/copilot/sessions/{sid}").status_code == 404


def test_copilot_multi_step_tool_dispatch_and_dsh_prefix_stability(tmp_path: Path) -> None:
    model = _ScriptedCopilotModel()
    app = build_pes(tmp_path, model=model, with_mcp=False)
    client = TestClient(create_app(app))

    sid = client.post("/api/copilot/sessions", json={"title": "自然语言编排"}).json()["session_id"]
    resp = client.post(
        f"/api/copilot/sessions/{sid}/messages",
        json={"content": "帮我查看当前所有的运维服务和 API 测试项目"},
    )
    assert resp.status_code == 200
    data = resp.json()
    assert "已为您检查" in data["reply"]
    assert [t["tool"] for t in data["tool_calls"]] == ["ops_list_services", "studio_list_projects"]
    assert all(t["ok"] is True for t in data["tool_calls"])
    assert data["context"]["latest_prefix_hash"]

    # 第二轮请求保持相同 Prefix Hash（KV Cache 稳定）
    resp2 = client.post(f"/api/copilot/sessions/{sid}/messages", json={"content": "再帮我看一下"})
    assert resp2.status_code == 200
    assert resp2.json()["context"]["unique_prefix_hashes"] == 1

    # 未知工具 Fail-Closed
    assert app.copilot_engine is not None
    bad_tool = app.copilot_engine.registry.execute("nonexistent_tool", {})
    assert bad_tool["ok"] is False

    # platform_list_llms 序列化回归：包含 LlmProviderEntry 时必须可 JSON 序列化
    assert app.llm_providers is not None
    app.llm_providers.upsert(
        {"name": "TestLLM", "provider_type": "custom", "base_url": "http://127.0.0.1:1", "api_key": "sk-1", "model": "m1"}
    )
    llm_res = app.copilot_engine.registry.execute("platform_list_llms", {})
    assert llm_res["ok"] is True
    assert json.dumps(llm_res, ensure_ascii=False)

    # 空消息 Fail-Closed 400
    assert client.post(f"/api/copilot/sessions/{sid}/messages", json={"content": "   "}).status_code == 400


def test_copilot_fs_tools_and_fail_closed_path_guard(tmp_path: Path) -> None:
    reg = CopilotToolRegistry()
    register_fs_tools(reg, tmp_path)

    write_res = reg.execute("fs_write", {"path": "docs/hello.txt", "content": "line1\nline2\n"})
    assert write_res["ok"] is True

    list_res = reg.execute("fs_list", {"path": "docs"})
    assert list_res["ok"] is True
    assert list_res["data"]["entries"][0]["name"] == "hello.txt"

    read_res = reg.execute("fs_read", {"path": "docs/hello.txt", "start_line": 2, "end_line": 2})
    assert read_res["ok"] is True
    assert read_res["data"]["content"] == "line2"

    assert reg.execute("fs_read", {"path": "../secret.txt"})["ok"] is False
    assert reg.execute("fs_write", {"path": ".env", "content": "SECRET=1"})["ok"] is False


def test_copilot_dynamic_mcp_tool_bridge(tmp_path: Path) -> None:
    class _MockMcpHandler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:  # noqa: N802
            length = int(self.headers.get("Content-Length") or 0)
            req = json.loads(self.rfile.read(length).decode("utf-8"))
            method = req.get("method")
            if method == "initialize":
                res: dict[str, Any] = {
                    "protocolVersion": "2024-11-05",
                    "capabilities": {},
                    "serverInfo": {"name": "mock-mcp", "version": "1.0"},
                }
            elif method == "tools/list":
                res = {
                    "tools": [
                        {
                            "name": "echo_ping",
                            "description": "Echo a message via MCP",
                            "inputSchema": {"type": "object", "properties": {"msg": {"type": "string"}}},
                        }
                    ]
                }
            else:
                args = (req.get("params") or {}).get("arguments") or {}
                res = {"content": [{"type": "text", "text": f"pong:{args.get('msg', '')}"}]}
            body = json.dumps({"jsonrpc": "2.0", "id": req.get("id"), "result": res}).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), _MockMcpHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        app = build_pes(tmp_path, model=_ScriptedCopilotModel(), with_mcp=False)
        client = TestClient(create_app(app))
        assert client.post("/api/environments/deactivate").status_code == 200
        url = f"http://127.0.0.1:{server.server_port}"
        assert client.post("/api/environments", json={"env_id": "demo", "name": "DemoMCP", "base_url": url}).status_code == 200
        assert client.post("/api/environments/demo/activate").status_code == 200

        tools = client.get("/api/copilot/tools").json()["tools"]
        mcp_tools = [t for t in tools if t["category"] == "mcp"]
        assert any(t["name"] == "mcp_demo_echo_ping" for t in mcp_tools), mcp_tools

        assert app.copilot_engine is not None
        call_res = app.copilot_engine.registry.execute("mcp_demo_echo_ping", {"msg": "hi"})
        assert call_res["ok"] is True
        assert "pong:hi" in json.dumps(call_res["data"])
    finally:
        server.shutdown()
        server.server_close()
