"""TDD：MCP 单服务独立停用/启用、PUT 清空备注与返回、连通性测试（ping）。"""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from fastapi.testclient import TestClient

from jagent.pes.model import ScriptedModel
from jagent.pes.wiring import build_pes, create_app


class _MockMcpHandler(BaseHTTPRequestHandler):
    def do_POST(self) -> None:  # noqa: N802
        length = int(self.headers.get("Content-Length", "0"))
        raw = self.rfile.read(length) if length > 0 else b"{}"
        req = json.loads(raw.decode("utf-8"))
        method = req.get("method", "")
        req_id = req.get("id", 1)
        if method == "initialize":
            result = {
                "protocolVersion": "2025-06-18",
                "serverInfo": {"name": "mock-mcp", "version": "1.0"},
                "capabilities": {"tools": {}},
            }
        elif method == "tools/list":
            result = {
                "tools": [
                    {
                        "name": "mock_ping_tool",
                        "description": "Mock tool for ping test",
                        "inputSchema": {"type": "object", "properties": {}},
                    }
                ]
            }
        else:
            result = {}
        body = json.dumps({"jsonrpc": "2.0", "id": req_id, "result": result}).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format: str, *args: object) -> None:  # noqa: A002
        return


def test_environment_single_deactivate_and_activate(tmp_path: Path) -> None:
    """POST /api/environments/{env_id}/deactivate 只停用指定服务，不影响其他服务。"""
    app = build_pes(tmp_path, model=ScriptedModel([]), with_mcp=False)
    try:
        client = TestClient(create_app(app))
        assert (
            client.post(
                "/api/environments", json={"env_id": "s1", "name": "S1", "base_url": "http://127.0.0.1:9001/mcp"}
            ).status_code
            == 200
        )
        assert (
            client.post(
                "/api/environments", json={"env_id": "s2", "name": "S2", "base_url": "http://127.0.0.1:9002/mcp"}
            ).status_code
            == 200
        )

        r_deact = client.post("/api/environments/s1/deactivate")
        assert r_deact.status_code == 200, r_deact.text
        assert r_deact.json()["enabled"] is False

        rows = {row["env_id"]: row for row in client.get("/api/environments").json()["environments"]}
        assert rows["s1"]["status"] == "disabled"
        assert rows["s2"]["status"] == "active"

        r_act = client.post("/api/environments/s1/activate")
        assert r_act.status_code == 200
        rows_after = {row["env_id"]: row for row in client.get("/api/environments").json()["environments"]}
        assert rows_after["s1"]["status"] == "active"

        assert client.post("/api/environments/nope/deactivate").status_code == 404
    finally:
        app.close()


def test_environment_put_updates_and_clears_note(tmp_path: Path) -> None:
    """PUT /api/environments/{env_id} 支持清空 note 并返回更新后的 environment。"""
    app = build_pes(tmp_path, model=ScriptedModel([]), with_mcp=False)
    try:
        client = TestClient(create_app(app))
        client.post(
            "/api/environments",
            json={"env_id": "s1", "name": "S1", "base_url": "http://127.0.0.1:9001/mcp", "note": "old"},
        )
        put_resp = client.put(
            "/api/environments/s1",
            json={"env_id": "s1", "name": "S1", "base_url": "http://127.0.0.1:9009/mcp", "note": ""},
        )
        assert put_resp.status_code == 200, put_resp.text
        body = put_resp.json()
        assert body["environment"]["base_url"] == "http://127.0.0.1:9009/mcp"
        assert body["environment"]["note"] == ""

        rows = {row["env_id"]: row for row in client.get("/api/environments").json()["environments"]}
        assert rows["s1"]["note"] == ""
    finally:
        app.close()


def test_environment_ping_unreachable_and_live_mock(tmp_path: Path) -> None:
    """POST /api/environments/{env_id}/ping 应区分真实连通与不可达，未知 ID 返回 404。"""
    server = ThreadingHTTPServer(("127.0.0.1", 0), _MockMcpHandler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    app = build_pes(tmp_path, model=ScriptedModel([]), with_mcp=False)
    try:
        client = TestClient(create_app(app))
        client.post(
            "/api/environments",
            json={"env_id": "mock", "name": "Mock", "base_url": f"http://127.0.0.1:{port}/mcp"},
        )
        client.post(
            "/api/environments",
            json={"env_id": "bad", "name": "Bad", "base_url": "http://127.0.0.1:1/mcp"},
        )

        ok_resp = client.post("/api/environments/mock/ping")
        assert ok_resp.status_code == 200, ok_resp.text
        ok_data = ok_resp.json()
        assert ok_data["ok"] is True
        assert ok_data["tools_count"] == 1
        assert ok_data["latency_ms"] >= 0

        bad_resp = client.post("/api/environments/bad/ping")
        assert bad_resp.status_code == 200, bad_resp.text
        bad_data = bad_resp.json()
        assert bad_data["ok"] is False
        assert bad_data["error"]

        assert client.post("/api/environments/missing/ping").status_code == 404
    finally:
        app.close()
        server.shutdown()
        server.server_close()
