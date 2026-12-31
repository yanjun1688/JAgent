"""回归：start_command 字段保真、probe-all 批量拉起、本机 URL 白名单（P0 缺陷修复）。"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from jagent.pes.adapters.mcp import MCPError
from jagent.pes.copilot.mcp_bridge import McpToolBridge
from jagent.pes.environments import EnvironmentStore
from jagent.pes.model import ScriptedModel
from jagent.pes.net import is_local_url
from jagent.pes.wiring import build_pes, create_app

LOCAL_URL = "http://127.0.0.1:8931/mcp"
LOCAL_CMD = 'python -m mock_mcp --port 8931'
REMOTE_URL = "https://example.com/mcp"
PROBE_ALL_KEYS = {"ok", "online", "offline", "total", "started", "skipped", "health"}


class _FakeMcpClient:
    """替身 MCP 客户端：绝不触网，只记录被调用信息。"""

    calls: list[dict[str, Any]] = []

    def __init__(self, url: str, api_key: str = "", **kwargs: Any) -> None:
        self.url = url
        self.api_key = api_key
        self.kwargs = kwargs
        _FakeMcpClient.calls.append({"url": url, "kwargs": kwargs})

    def __enter__(self) -> _FakeMcpClient:
        return self

    def __exit__(self, *exc: object) -> bool:
        return False

    def initialize(self, *, timeout: float | None = None) -> dict[str, Any]:
        return {"protocolVersion": "2025-06-18"}

    def list_tools(self, *, timeout: float | None = None) -> list[dict[str, Any]]:
        return [{"name": "mock_ping_tool", "description": "mock", "inputSchema": {"type": "object"}}]


def _stub_process_and_mcp(monkeypatch: Any) -> list[list[str]]:
    """拦截进程拉起与 MCP 客户端，返回 argv 记账列表。"""
    spawned: list[list[str]] = []

    def _fake_popen(argv: list[str], **kwargs: Any) -> Any:
        spawned.append(list(argv))
        return object()

    _FakeMcpClient.calls = []
    monkeypatch.setattr("jagent.pes.routes_domain.subprocess.Popen", _fake_popen)
    monkeypatch.setattr("jagent.pes.routes_domain.MCPClient", _FakeMcpClient)
    monkeypatch.setattr("jagent.pes.copilot.mcp_bridge.MCPClient", _FakeMcpClient)
    return spawned


def test_set_enabled_and_disable_all_preserve_start_command(tmp_path: Path) -> None:
    """set_enabled / disable_all 不得抹掉 start_command（含落盘结果）。"""
    path = tmp_path / "environments.json"
    store = EnvironmentStore(path)
    store.upsert(env_id="local", name="local", url=LOCAL_URL, start_command=LOCAL_CMD)

    assert store.set_enabled("local", False) is True
    assert store.set_enabled("local", True) is True
    entry = store.get("local")
    assert entry is not None and entry.start_command == LOCAL_CMD

    store.disable_all()
    entry_after = store.get("local")
    assert entry_after is not None and entry_after.start_command == LOCAL_CMD
    assert entry_after.enabled is False

    reloaded = EnvironmentStore(path)
    persisted = reloaded.get("local")
    assert persisted is not None and persisted.start_command == LOCAL_CMD


def test_probe_all_starts_enabled_local_entry_and_returns_full_keys(tmp_path: Path, monkeypatch: Any) -> None:
    """已启用且配置 start_command 的本机条目应被 probe-all 拉起，且响应键集完整。"""
    spawned = _stub_process_and_mcp(monkeypatch)
    app = build_pes(tmp_path, model=ScriptedModel([]), with_mcp=False)
    try:
        client = TestClient(create_app(app))
        created = client.post(
            "/api/environments",
            json={"env_id": "local_srv", "name": "local_srv", "base_url": LOCAL_URL, "start_command": LOCAL_CMD},
        )
        assert created.status_code == 200, created.text

        probe = client.post("/api/environments/probe-all")
        assert probe.status_code == 200, probe.text
        body = probe.json()
        assert set(body.keys()) == PROBE_ALL_KEYS
        assert body["skipped"] == []
        assert body["ok"] is True
        assert "local_srv" in body["started"]
        assert body["total"] == len(body["health"])
        assert body["offline"] == body["total"] - body["online"]
        assert body["health"]["local_srv"]["status"] == "online"
        assert body["health"]["local_srv"]["tools_count"] == 1
        assert spawned == [["python", "-m", "mock_mcp", "--port", "8931"]]

        rows = {row["env_id"]: row for row in client.get("/api/environments").json()["environments"]}
        assert rows["local_srv"]["start_command"] == LOCAL_CMD
    finally:
        app.close()


def test_start_route_spawns_local_entry_and_keeps_start_command(tmp_path: Path, monkeypatch: Any) -> None:
    """本机 URL 条目的一键启动正常路径：拉起一次进程并保留 start_command。"""
    spawned = _stub_process_and_mcp(monkeypatch)
    app = build_pes(tmp_path, model=ScriptedModel([]), with_mcp=False)
    try:
        client = TestClient(create_app(app))
        client.post(
            "/api/environments",
            json={"env_id": "local_srv", "name": "local_srv", "base_url": LOCAL_URL, "start_command": LOCAL_CMD},
        )
        resp = client.post("/api/environments/local_srv/start")
        assert resp.status_code == 200, resp.text
        data = resp.json()
        assert data["ok"] is True
        assert data["env_id"] == "local_srv"
        assert data["tools_count"] == 1
        assert spawned == [["python", "-m", "mock_mcp", "--port", "8931"]]

        rows = {row["env_id"]: row for row in client.get("/api/environments").json()["environments"]}
        assert rows["local_srv"]["start_command"] == LOCAL_CMD
    finally:
        app.close()


def test_start_route_forbids_remote_url_before_spawning(tmp_path: Path, monkeypatch: Any) -> None:
    """远程 https 条目即使配置了 start_command 也必须 403，且绝不调用 Popen。"""
    spawned = _stub_process_and_mcp(monkeypatch)
    app = build_pes(tmp_path, model=ScriptedModel([]), with_mcp=False)
    try:
        client = TestClient(create_app(app))
        client.post(
            "/api/environments",
            json={
                "env_id": "remote_srv",
                "name": "remote_srv",
                "base_url": REMOTE_URL,
                "start_command": "calc.exe",
            },
        )
        resp = client.post("/api/environments/remote_srv/start")
        assert resp.status_code == 403, resp.text
        assert "本机" in resp.json()["detail"]
        assert spawned == []
        assert _FakeMcpClient.calls == []

        probe = client.post("/api/environments/probe-all")
        assert probe.status_code == 200, probe.text
        body = probe.json()
        assert body["started"] == []
        assert body["ok"] is False
        assert len(body["skipped"]) == 1
        assert body["skipped"][0]["env_id"] == "remote_srv"
        assert spawned == []
    finally:
        app.close()


def test_probe_all_fails_closed_and_records_skipped_entry(tmp_path: Path, monkeypatch: Any) -> None:
    """单条被拒（403 远程）时：ok 必须为 False，skipped 记录原因，本机条目仍照常拉起。"""
    spawned = _stub_process_and_mcp(monkeypatch)
    app = build_pes(tmp_path, model=ScriptedModel([]), with_mcp=False)
    try:
        client = TestClient(create_app(app))
        client.post(
            "/api/environments",
            json={"env_id": "local_srv", "name": "local_srv", "base_url": LOCAL_URL, "start_command": LOCAL_CMD},
        )
        client.post(
            "/api/environments",
            json={"env_id": "remote_srv", "name": "remote_srv", "base_url": REMOTE_URL, "start_command": "calc.exe"},
        )

        probe = client.post("/api/environments/probe-all")
        assert probe.status_code == 200, probe.text
        body = probe.json()
        assert set(body.keys()) == PROBE_ALL_KEYS
        assert body["ok"] is False
        assert body["started"] == ["local_srv"]
        assert len(body["skipped"]) == 1
        item = body["skipped"][0]
        assert set(item.keys()) == {"env_id", "reason"}
        assert item["env_id"] == "remote_srv"
        assert "本机" in item["reason"]
        assert spawned == [["python", "-m", "mock_mcp", "--port", "8931"]]
    finally:
        app.close()


def test_probe_all_returns_503_when_registry_missing(tmp_path: Path, monkeypatch: Any) -> None:
    """registry 缺失时 probe-all 必须 fail-closed 返回 503，不得静默返回全 0 成功。"""
    _stub_process_and_mcp(monkeypatch)
    app = build_pes(tmp_path, model=ScriptedModel([]), with_mcp=False)
    try:
        client = TestClient(create_app(app))
        app.copilot_engine = None
        probe = client.post("/api/environments/probe-all")
        assert probe.status_code == 503, probe.text
        assert "注册表" in probe.json()["detail"]
    finally:
        app.close()


def test_start_route_retries_until_mcp_client_succeeds(tmp_path: Path, monkeypatch: Any) -> None:
    """_start_mcp_server 重试分支：首次 MCPError、二次成功 → ok True 且 tools_count 正确。"""
    spawned = _stub_process_and_mcp(monkeypatch)
    attempts: list[int] = []

    class _FlakyClient(_FakeMcpClient):
        def initialize(self, *, timeout: float | None = None) -> dict[str, Any]:
            attempts.append(timeout or 0)
            if len(attempts) == 1:
                raise MCPError("transient failure")
            return {"protocolVersion": "2025-06-18"}

    monkeypatch.setattr("jagent.pes.routes_domain.MCPClient", _FlakyClient)
    app = build_pes(tmp_path, model=ScriptedModel([]), with_mcp=False)
    try:
        client = TestClient(create_app(app))
        client.post(
            "/api/environments",
            json={"env_id": "local_srv", "name": "local_srv", "base_url": LOCAL_URL, "start_command": LOCAL_CMD},
        )
        resp = client.post("/api/environments/local_srv/start")
        assert resp.status_code == 200, resp.text
        data = resp.json()
        assert data["ok"] is True
        assert data["tools_count"] == 1
        assert len(attempts) == 2
        assert spawned == [["python", "-m", "mock_mcp", "--port", "8931"]]
    finally:
        app.close()


def test_environment_rows_expose_is_local_flag(tmp_path: Path) -> None:
    """GET /api/environments 每个条目必须由后端下发 is_local（前端不再自行判定）。"""
    app = build_pes(tmp_path, model=ScriptedModel([]), with_mcp=False)
    try:
        client = TestClient(create_app(app))
        client.post(
            "/api/environments",
            json={"env_id": "local_srv", "name": "local_srv", "base_url": LOCAL_URL},
        )
        client.post(
            "/api/environments",
            json={"env_id": "remote_srv", "name": "remote_srv", "base_url": REMOTE_URL},
        )
        rows = {row["env_id"]: row for row in client.get("/api/environments").json()["environments"]}
        assert rows["local_srv"]["is_local"] is True
        assert rows["remote_srv"]["is_local"] is False
    finally:
        app.close()


def test_is_local_url_accepts_only_loopback_hosts() -> None:
    """is_local_url 是唯一的本机判定实现，仅放行 127.0.0.1 / localhost / ::1。"""
    assert is_local_url("http://127.0.0.1:8931/mcp") is True
    assert is_local_url("http://localhost:8931/mcp") is True
    assert is_local_url("http://[::1]:8931/mcp") is True
    assert is_local_url("https://example.com/mcp") is False
    assert is_local_url("http://10.0.0.5:8931/mcp") is False
    assert is_local_url("not-a-url") is False


def test_record_probe_offline_zeroes_tools_count(tmp_path: Path) -> None:
    """record_probe(ok=False) 必须把 tools_count 归零并标记 offline。"""
    store = EnvironmentStore(tmp_path / "environments.json")
    store.upsert(env_id="srv", name="srv", url=LOCAL_URL)
    bridge = McpToolBridge(store)

    bridge.record_probe("srv", ok=True, tools_count=3, detail="已连接 · 3 工具", url=LOCAL_URL)
    assert bridge.health_snapshot()["srv"]["status"] == "online"
    assert bridge.health_snapshot()["srv"]["tools_count"] == 3

    bridge.record_probe("srv", ok=False, tools_count=7, detail="连接被拒绝", url=LOCAL_URL)
    snap = bridge.health_snapshot()["srv"]
    assert snap["status"] == "offline"
    assert snap["tools_count"] == 0
    assert snap["detail"] == "连接被拒绝"
