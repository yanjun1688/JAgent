"""Ops 服务目录、确定性 Runbook 引擎与风险分级审批门禁测试。"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from jagent.pes.harness.store import EventStore
from jagent.pes.ops.docker_adapter import DockerComposeAdapter
from jagent.pes.ops.models import IncidentStatus, assert_incident_transition
from jagent.pes.ops.ports import RuntimeCommandResult
from jagent.pes.ops.runbooks import RunbookEngine
from jagent.pes.ops.store import OpsStore
from jagent.pes.ports import NoModel
from jagent.pes.wiring import build_pes, create_app


class _FakeRuntime:
    def __init__(self, *, fail_up: bool = False) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.fail_up = fail_up

    def compose_up(self, workspace: Path, compose_file: str, *, build: bool = True) -> RuntimeCommandResult:
        self.calls.append(("compose_up", {"workspace": str(workspace), "compose_file": compose_file, "build": build}))
        if self.fail_up:
            return RuntimeCommandResult(ok=False, exit_code=1, stdout="", stderr="docker daemon error")
        return RuntimeCommandResult(ok=True, exit_code=0, stdout="started", stderr="")

    def compose_down(self, workspace: Path, compose_file: str, *, volumes: bool = False) -> RuntimeCommandResult:
        self.calls.append(("compose_down", {"compose_file": compose_file, "volumes": volumes}))
        return RuntimeCommandResult(ok=True, exit_code=0, stdout="stopped", stderr="")

    def compose_restart(self, workspace: Path, compose_file: str, *, service: str = "") -> RuntimeCommandResult:
        self.calls.append(("compose_restart", {"compose_file": compose_file, "service": service}))
        return RuntimeCommandResult(ok=True, exit_code=0, stdout="restarted", stderr="")

    def container_status(self, workspace: Path, compose_file: str) -> RuntimeCommandResult:
        self.calls.append(("container_status", {"compose_file": compose_file}))
        return RuntimeCommandResult(ok=True, exit_code=0, stdout='[{"Name":"api","State":"running"}]', stderr="")

    def container_logs(self, workspace: Path, compose_file: str, *, tail: int = 80) -> RuntimeCommandResult:
        self.calls.append(("container_logs", {"tail": tail}))
        return RuntimeCommandResult(ok=True, exit_code=0, stdout="2026-12-30 OK /healthz 200", stderr="")

    def exec_in_container(
        self, workspace: Path, compose_file: str, *, service: str, cmd: tuple[str, ...]
    ) -> RuntimeCommandResult:
        self.calls.append(("exec_in_container", {"service": service, "cmd": list(cmd)}))
        return RuntimeCommandResult(ok=True, exit_code=0, stdout="seeded", stderr="")


class _FakeTelemetry:
    def __init__(self, *, healthy: bool = True) -> None:
        self.healthy = healthy

    def probe_http(self, url: str, *, timeout_s: float = 5.0) -> dict[str, Any]:
        return {
            "url": url,
            "ok": self.healthy,
            "status_code": 200 if self.healthy else 503,
            "latency_ms": 18,
            "body_preview": '{"status":"ok"}' if self.healthy else "unavailable",
        }

    def fetch_schema(self, url: str, *, timeout_s: float = 10.0) -> str:
        return '{"openapi":"3.0.3","info":{"title":"t","version":"1.0"},"paths":{}}'


def _make_workspace(tmp_path: Path) -> Path:
    ws = tmp_path / "sut"
    ws.mkdir()
    (ws / "docker-compose.yml").write_text("services:\n  api:\n    image: alpine\n", encoding="utf-8")
    return ws


def test_service_registry_validation_fail_closed(tmp_path: Path) -> None:
    store = OpsStore(tmp_path / "ops")
    ws = _make_workspace(tmp_path)
    svc = store.create_service(
        name="store",
        workspace_path=str(ws),
        compose_file="docker-compose.yml",
        base_url="http://127.0.0.1:8100",
        health_url="http://127.0.0.1:8100/healthz",
    )
    assert svc.name == "store"
    assert len(store.list_services()) == 1

    with pytest.raises(ValueError, match="已存在"):
        store.create_service(name="store", workspace_path=str(ws), compose_file="docker-compose.yml")

    with pytest.raises(ValueError, match="不存在"):
        store.create_service(name="bad", workspace_path=str(tmp_path / "missing"), compose_file="docker-compose.yml")

    with pytest.raises(ValueError, match="越界"):
        store.create_service(name="escape", workspace_path=str(ws), compose_file="../evil.yml")


def test_incident_state_machine_rejects_invalid_transition() -> None:
    assert_incident_transition(IncidentStatus.OPEN, IncidentStatus.INVESTIGATING)
    with pytest.raises(ValueError, match="非法状态迁移"):
        assert_incident_transition(IncidentStatus.OPEN, IncidentStatus.MITIGATED)


def test_low_risk_runbook_auto_executes_and_logs_events(tmp_path: Path) -> None:
    ws = _make_workspace(tmp_path)
    ops_store = OpsStore(tmp_path / "ops")
    events = EventStore(tmp_path / "events.db")
    runtime = _FakeRuntime()
    telemetry = _FakeTelemetry(healthy=True)
    svc = ops_store.create_service(
        name="store",
        workspace_path=str(ws),
        compose_file="docker-compose.yml",
        base_url="http://127.0.0.1:8100",
        health_url="http://127.0.0.1:8100/healthz",
    )
    engine = RunbookEngine(store=ops_store, runtime=runtime, telemetry=telemetry, event_store=events)

    ex = engine.trigger(svc.service_id, "health_check", {})
    assert ex.status == "succeeded"
    assert ex.risk_level == "low"
    assert ex.output["http_probe"]["ok"] is True
    assert any(c[0] == "container_status" for c in runtime.calls)
    assert len(events.read(run_id=f"ops_{ex.exec_id}")) >= 2


def test_medium_and_high_runbooks_require_approval_gate(tmp_path: Path) -> None:
    ws = _make_workspace(tmp_path)
    ops_store = OpsStore(tmp_path / "ops")
    events = EventStore(tmp_path / "events.db")
    runtime = _FakeRuntime()
    svc = ops_store.create_service(name="store", workspace_path=str(ws), compose_file="docker-compose.yml")
    engine = RunbookEngine(store=ops_store, runtime=runtime, telemetry=_FakeTelemetry(), event_store=events)

    ex = engine.trigger(svc.service_id, "deploy_compose", {"build": False})
    assert ex.status == "pending_approval"
    assert ex.risk_level == "medium"
    assert ex.rollback_runbook_id == "stop_service"
    assert runtime.calls == []

    approved = engine.decide(ex.exec_id, decision="approve", comment="release ok")
    assert approved.status == "succeeded"
    assert runtime.calls[0][0] == "compose_up"
    assert runtime.calls[0][1]["build"] is False

    ex_stop = engine.trigger(svc.service_id, "stop_service", {})
    assert ex_stop.status == "pending_approval"
    assert ex_stop.risk_level == "high"
    rejected = engine.decide(ex_stop.exec_id, decision="reject", comment="keep running")
    assert rejected.status == "rejected"
    assert len(runtime.calls) == 1


def test_exec_container_cmd_rejects_non_whitelist_command(tmp_path: Path) -> None:
    ws = _make_workspace(tmp_path)
    ops_store = OpsStore(tmp_path / "ops")
    svc = ops_store.create_service(name="store", workspace_path=str(ws), compose_file="docker-compose.yml")
    engine = RunbookEngine(store=ops_store, runtime=_FakeRuntime(), telemetry=_FakeTelemetry())

    with pytest.raises(ValueError, match="白名单"):
        engine.trigger(svc.service_id, "exec_container_cmd", {"service": "api", "command": "rm -rf /"})


def test_docker_adapter_rejects_path_traversal(tmp_path: Path) -> None:
    ws = _make_workspace(tmp_path)
    adapter = DockerComposeAdapter()
    with pytest.raises(ValueError, match="越界"):
        adapter.compose_up(ws, "../outside.yml")


def test_ops_http_routes_end_to_end(tmp_path: Path) -> None:
    ws = _make_workspace(tmp_path)
    app = build_pes(tmp_path / "data", model=NoModel(), with_mcp=False)
    app.runbook_engine.runtime = _FakeRuntime()  # type: ignore[union-attr]
    app.runbook_engine.telemetry = _FakeTelemetry()  # type: ignore[union-attr]
    client = TestClient(create_app(app))

    svc_resp = client.post(
        "/api/ops/services",
        json={
            "name": "store",
            "workspace_path": str(ws),
            "compose_file": "docker-compose.yml",
            "base_url": "http://127.0.0.1:8100",
            "health_url": "http://127.0.0.1:8100/healthz",
        },
    )
    assert svc_resp.status_code == 200
    service_id = svc_resp.json()["service_id"]

    exec_resp = client.post("/api/ops/executions", json={"service_id": service_id, "runbook_id": "deploy_compose"})
    assert exec_resp.status_code == 200
    exec_id = exec_resp.json()["exec_id"]
    assert exec_resp.json()["status"] == "pending_approval"

    dec_resp = client.post(f"/api/ops/executions/{exec_id}/decision", json={"decision": "approve"})
    assert dec_resp.status_code == 200
    assert dec_resp.json()["status"] == "succeeded"


def test_local_process_service_validation_and_dispatch(tmp_path: Path) -> None:
    ws = tmp_path / "local_svc"
    ws.mkdir()
    store = OpsStore(tmp_path / "ops")
    with pytest.raises(ValueError, match="manage.py"):
        store.create_service(name="bad_local", workspace_path=str(ws), runtime_mode="local_process")
    (ws / "manage.py").write_text("print('ok')\n", encoding="utf-8")
    svc = store.create_service(name="good_local", workspace_path=str(ws), runtime_mode="local_process", port=8100)
    assert svc.runtime_mode == "local_process"
    local_rt = _FakeRuntime()
    engine = RunbookEngine(
        store=store,
        runtime=_FakeRuntime(),
        telemetry=_FakeTelemetry(),
        local_runtime=local_rt,
    )
    ex = engine.trigger(svc.service_id, "health_check", {})
    assert ex.status == "succeeded"
    assert len(local_rt.calls) == 1
