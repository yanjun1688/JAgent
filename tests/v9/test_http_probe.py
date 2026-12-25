"""TDD：只读 HTTP 探活工具（http.probe）与共享凭据注入/脱敏。"""

from __future__ import annotations

import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from jagent.pes.adapters.http_probe import build_http_probe_bundle
from jagent.pes.auth import CredentialStore


class _MockProbeHandler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:  # noqa: N802
        self.server.last_path = self.path  # type: ignore[attr-defined]
        self.server.last_headers = {k.lower(): v for k, v in self.headers.items()}  # type: ignore[attr-defined]
        if self.path.startswith("/protected"):
            body = b'{"error":"unauthorized"}'
            self.send_response(401)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        auth_val = self.headers.get("Authorization", "")
        body = f'{{"ok":true,"echo_auth":"{auth_val}"}}'.encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_HEAD(self) -> None:  # noqa: N802
        self.server.last_path = self.path  # type: ignore[attr-defined]
        self.send_response(200)
        self.send_header("Content-Type", "text/plain")
        self.end_headers()

    def log_message(self, format: str, *args: object) -> None:  # noqa: A002
        return


def test_http_probe_get_and_head_with_shared_credential_and_redaction(tmp_path: Path) -> None:
    """http.probe 应注入共享凭据、支持 GET/HEAD，并对响应中的明文密钥脱敏。"""
    server = ThreadingHTTPServer(("127.0.0.1", 0), _MockProbeHandler)
    server.last_path = ""  # type: ignore[attr-defined]
    server.last_headers = {}  # type: ignore[attr-defined]
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        creds = CredentialStore(tmp_path / "credentials.json", env={})
        creds.upsert(cred_id="probe_cred", name="Probe", scheme="bearer", secret="top-secret-xyz")
        bundle = build_http_probe_bundle(creds)
        ws = tmp_path / "ws"
        ws.mkdir()

        r_get = bundle.fn(
            {"url": f"http://127.0.0.1:{port}/health", "method": "GET", "credential_id": "probe_cred"},
            ws,
            10.0,
        )
        assert r_get.ok is True, r_get
        assert r_get.data["reachable"] is True
        assert r_get.data["status_code"] == 200
        assert r_get.data["ok_2xx"] is True
        assert server.last_headers.get("authorization") == "Bearer top-secret-xyz"  # type: ignore[attr-defined]
        assert "top-secret-xyz" not in r_get.data["body_excerpt"]
        assert "***" in r_get.data["body_excerpt"]

        r_head = bundle.fn(
            {"url": f"http://127.0.0.1:{port}/health", "method": "HEAD"},
            ws,
            10.0,
        )
        assert r_head.ok is True
        assert r_head.data["status_code"] == 200
    finally:
        server.shutdown()
        server.server_close()


def test_http_probe_query_credential_and_401_status(tmp_path: Path) -> None:
    """http.probe 应支持 query 鉴权并如实返回 401 状态（ok_2xx=False）。"""
    server = ThreadingHTTPServer(("127.0.0.1", 0), _MockProbeHandler)
    server.last_path = ""  # type: ignore[attr-defined]
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        creds = CredentialStore(tmp_path / "credentials.json", env={})
        creds.upsert(cred_id="amap_probe", name="Amap", scheme="query", param_name="key", secret="q-999")
        bundle = build_http_probe_bundle(creds)
        ws = tmp_path / "ws"
        ws.mkdir()

        res = bundle.fn(
            {"url": f"http://127.0.0.1:{port}/protected", "credential_id": "amap_probe"},
            ws,
            10.0,
        )
        assert res.ok is True, res
        assert res.data["reachable"] is True
        assert res.data["status_code"] == 401
        assert res.data["ok_2xx"] is False
        assert "key=q-999" in server.last_path  # type: ignore[attr-defined]
    finally:
        server.shutdown()
        server.server_close()


def test_http_probe_rejects_mutating_methods_and_invalid_url(tmp_path: Path) -> None:
    """http.probe 拒绝非 GET/HEAD 方法、非法协议与未知凭据 ID。"""
    creds = CredentialStore(tmp_path / "credentials.json", env={})
    bundle = build_http_probe_bundle(creds)
    ws = tmp_path / "ws"
    ws.mkdir()

    r_post = bundle.fn({"url": "http://127.0.0.1:8021/healthz", "method": "POST"}, ws, 10.0)
    assert r_post.ok is False and r_post.error_code == "invalid_args"

    r_file = bundle.fn({"url": "file:///etc/passwd"}, ws, 10.0)
    assert r_file.ok is False and r_file.error_code == "invalid_args"

    r_cred = bundle.fn({"url": "http://127.0.0.1:8021/healthz", "credential_id": "missing_cred"}, ws, 10.0)
    assert r_cred.ok is False and r_cred.error_code == "not_found"


def test_http_probe_unreachable_returns_structured_false(tmp_path: Path) -> None:
    """目标端口不可达时返回 ok=True, reachable=False 及结构化错误原因。"""
    creds = CredentialStore(tmp_path / "credentials.json", env={})
    bundle = build_http_probe_bundle(creds)
    ws = tmp_path / "ws"
    ws.mkdir()

    res = bundle.fn({"url": "http://127.0.0.1:1/health"}, ws, 5.0)
    assert res.ok is True, res
    assert res.data["reachable"] is False
    assert res.data["status_code"] == 0
    assert res.data["ok_2xx"] is False
    assert res.data["error"]


def test_example_directory_provider_loads_cleanly() -> None:
    """S1 示例外置能力包必须能被 DirectoryProvider 正确解析加载。"""
    from jagent.pes.providers import DirectoryProvider

    root = Path(__file__).resolve().parents[2] / "examples" / "providers"
    caps = DirectoryProvider(root).capabilities()
    names = [cap.name for cap in caps]
    assert "sample_api_health_probe" in names
