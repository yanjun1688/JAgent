"""TDD：共享凭据库（CredentialStore）与统一鉴权注入器（apply_auth）。"""

from __future__ import annotations

import base64
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from fastapi.testclient import TestClient

from jagent.pes.auth import CredentialStore, ResolvedAuth, apply_auth
from jagent.pes.model import ScriptedModel
from jagent.pes.wiring import build_pes, create_app


class _MockAuthMcpHandler(BaseHTTPRequestHandler):
    def do_POST(self) -> None:  # noqa: N802
        self.server.last_path = self.path  # type: ignore[attr-defined]
        self.server.last_headers = {k.lower(): v for k, v in self.headers.items()}  # type: ignore[attr-defined]
        length = int(self.headers.get("Content-Length", "0"))
        raw = self.rfile.read(length) if length > 0 else b"{}"
        req = json.loads(raw.decode("utf-8"))
        method = req.get("method", "")
        req_id = req.get("id", 1)
        if method == "initialize":
            result = {
                "protocolVersion": "2025-06-18",
                "serverInfo": {"name": "mock-auth-mcp", "version": "1.0"},
                "capabilities": {"tools": {}},
            }
        elif method == "tools/list":
            result = {
                "tools": [
                    {
                        "name": "mock_tool",
                        "description": "Mock tool for auth test",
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


def test_apply_auth_all_schemes() -> None:
    """apply_auth 必须统一支持 none / bearer / header / query / basic。"""
    base_url = "https://api.example.com/mcp?v=1"
    base_headers = {"Content-Type": "application/json"}

    u0, h0 = apply_auth(base_url, base_headers, ResolvedAuth(scheme="none", secret="x"))
    assert u0 == base_url and h0 == base_headers

    u1, h1 = apply_auth(base_url, base_headers, ResolvedAuth(scheme="bearer", secret="tok-1"))
    assert u1 == base_url and h1["Authorization"] == "Bearer tok-1"

    u2, h2 = apply_auth(
        base_url,
        base_headers,
        ResolvedAuth(scheme="header", header_name="X-Custom-Key", secret="key-2"),
    )
    assert u2 == base_url and h2["X-Custom-Key"] == "key-2"

    u3, h3 = apply_auth(
        base_url,
        base_headers,
        ResolvedAuth(scheme="query", param_name="key", secret="amap-3"),
    )
    assert "v=1" in u3 and "key=amap-3" in u3
    assert "Authorization" not in h3

    u4, h4 = apply_auth(
        base_url,
        base_headers,
        ResolvedAuth(scheme="basic", username="alice", secret="pw-4"),
    )
    expected_basic = base64.b64encode(b"alice:pw-4").decode("ascii")
    assert u4 == base_url and h4["Authorization"] == f"Basic {expected_basic}"


def test_credential_store_crud_and_env_ref_resolution(tmp_path: Path) -> None:
    """CredentialStore 支持密文落盘与 env_ref 解析，读接口永不泄露明文密钥。"""
    store = CredentialStore(tmp_path / "credentials.json", env={"MY_SECRET": "from-env"})
    store.upsert(
        cred_id="env_cred",
        name="环境变量凭据",
        scheme="header",
        header_name="X-api-key",
        env_ref="MY_SECRET",
    )
    store.upsert(
        cred_id="direct_cred",
        name="直填凭据",
        scheme="bearer",
        secret="raw-secret-123",
    )

    resolved_env = store.resolve("env_cred")
    assert resolved_env is not None
    assert resolved_env.secret == "from-env"
    assert resolved_env.header_name == "X-api-key"

    resolved_direct = store.resolve("direct_cred")
    assert resolved_direct is not None
    assert resolved_direct.secret == "raw-secret-123"

    # 更新备注而不传 secret 时，保留原 secret
    store.upsert(cred_id="direct_cred", name="直填凭据改名", scheme="bearer", secret="", note="updated")
    assert store.resolve("direct_cred") is not None
    assert store.resolve("direct_cred").secret == "raw-secret-123"  # type: ignore[union-attr]

    rows = {r["cred_id"]: r for r in store.rows()}
    assert rows["direct_cred"]["secret_mask"] == "***"
    assert "raw-secret-123" not in json.dumps(rows, ensure_ascii=False)
    assert "from-env" not in json.dumps(rows, ensure_ascii=False)


def test_credentials_api_and_mcp_shared_credential_binding(tmp_path: Path) -> None:
    """MCP 服务引用共享凭据后，query/bearer 注入、引用保护（409）与密钥轮换立即可用。"""
    server = ThreadingHTTPServer(("127.0.0.1", 0), _MockAuthMcpHandler)
    server.last_path = ""  # type: ignore[attr-defined]
    server.last_headers = {}  # type: ignore[attr-defined]
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    app = build_pes(tmp_path, model=ScriptedModel([]), with_mcp=False)
    try:
        client = TestClient(create_app(app))
        assert (
            client.post(
                "/api/credentials",
                json={
                    "cred_id": "amap_cred",
                    "name": "高德 Key",
                    "scheme": "query",
                    "param_name": "key",
                    "secret": "amap-999",
                },
            ).status_code
            == 200
        )
        assert (
            client.post(
                "/api/credentials",
                json={
                    "cred_id": "apfx_cred",
                    "name": "Apifox Token",
                    "scheme": "bearer",
                    "secret": "apfx-888",
                },
            ).status_code
            == 200
        )

        # 绑定 query 凭据到 MCP 服务
        assert (
            client.post(
                "/api/environments",
                json={
                    "env_id": "amap_mock",
                    "name": "Amap Mock",
                    "base_url": f"http://127.0.0.1:{port}/mcp",
                    "credential_id": "amap_cred",
                },
            ).status_code
            == 200
        )
        p1 = client.post("/api/environments/amap_mock/ping")
        assert p1.status_code == 200 and p1.json()["ok"] is True
        assert "key=amap-999" in server.last_path  # type: ignore[attr-defined]

        # 引用保护：被引用时不可删除（409）
        creds = {c["cred_id"]: c for c in client.get("/api/credentials").json()["credentials"]}
        assert creds["amap_cred"]["used_by"] == ["amap_mock"]
        assert client.delete("/api/credentials/amap_cred").status_code == 409

        # 删除 MCP 后即可删除凭据
        assert client.delete("/api/environments/amap_mock").status_code == 200
        assert client.delete("/api/credentials/amap_cred").status_code == 200

        # 绑定 bearer 凭据并验证密钥轮换无需改 MCP 配置
        assert (
            client.post(
                "/api/environments",
                json={
                    "env_id": "apfx_mock",
                    "name": "Apifox Mock",
                    "base_url": f"http://127.0.0.1:{port}/mcp",
                    "credential_id": "apfx_cred",
                },
            ).status_code
            == 200
        )
        assert client.post("/api/environments/apfx_mock/ping").json()["ok"] is True
        assert server.last_headers.get("authorization") == "Bearer apfx-888"  # type: ignore[attr-defined]

        assert (
            client.put(
                "/api/credentials/apfx_cred",
                json={
                    "cred_id": "apfx_cred",
                    "name": "Apifox Token",
                    "scheme": "bearer",
                    "secret": "apfx-rotated-999",
                },
            ).status_code
            == 200
        )
        assert client.post("/api/environments/apfx_mock/ping").json()["ok"] is True
        assert server.last_headers.get("authorization") == "Bearer apfx-rotated-999"  # type: ignore[attr-defined]
    finally:
        app.close()
        server.shutdown()
        server.server_close()
