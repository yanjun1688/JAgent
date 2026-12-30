"""前瞻巡检、异常趋势预测与 OpenAPI 契约漂移检测测试。"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from jagent.pes.api_studio import ApiProjectStore
from jagent.pes.ops.models import SignalEvent, utc_now
from jagent.pes.ops.monitor import ProactiveMonitor
from jagent.pes.ops.ports import RuntimeCommandResult
from jagent.pes.ops.store import OpsStore
from jagent.pes.ops.telemetry import diff_openapi_operations
from jagent.pes.ports import NoModel
from jagent.pes.wiring import build_pes, create_app


class _FakeRuntime:
    def compose_up(self, workspace: Path, compose_file: str, *, build: bool = True) -> RuntimeCommandResult:
        return RuntimeCommandResult(ok=True, exit_code=0, stdout="", stderr="")

    def compose_down(self, workspace: Path, compose_file: str, *, volumes: bool = False) -> RuntimeCommandResult:
        return RuntimeCommandResult(ok=True, exit_code=0, stdout="", stderr="")

    def compose_restart(self, workspace: Path, compose_file: str, *, service: str = "") -> RuntimeCommandResult:
        return RuntimeCommandResult(ok=True, exit_code=0, stdout="", stderr="")

    def container_status(self, workspace: Path, compose_file: str) -> RuntimeCommandResult:
        return RuntimeCommandResult(ok=True, exit_code=0, stdout='[{"Name":"api","State":"running"}]', stderr="")

    def container_logs(self, workspace: Path, compose_file: str, *, tail: int = 80) -> RuntimeCommandResult:
        return RuntimeCommandResult(ok=True, exit_code=0, stdout="ok", stderr="")

    def exec_in_container(
        self, workspace: Path, compose_file: str, *, service: str, cmd: tuple[str, ...]
    ) -> RuntimeCommandResult:
        return RuntimeCommandResult(ok=True, exit_code=0, stdout="", stderr="")


class _LiveTelemetry:
    def __init__(self, *, latency_ms: int = 20, extra_path: bool = False) -> None:
        self.latency_ms = latency_ms
        self.extra_path = extra_path

    def probe_http(self, url: str, *, timeout_s: float = 5.0) -> dict[str, Any]:
        return {"url": url, "ok": True, "status_code": 200, "latency_ms": self.latency_ms, "body_preview": '{"status":"ok"}'}

    def fetch_schema(self, url: str, *, timeout_s: float = 10.0) -> str:
        paths: dict[str, Any] = {"/healthz": {"get": {"responses": {"200": {"description": "ok"}}}}}
        if self.extra_path:
            paths["/api/v1/new-endpoint"] = {"post": {"responses": {"201": {"description": "created"}}}}
        return json.dumps({"openapi": "3.0.3", "info": {"title": "store", "version": "1.0"}, "paths": paths})


def test_diff_openapi_operations_detects_added_and_removed() -> None:
    baseline = [{"method": "GET", "path": "/a"}, {"method": "POST", "path": "/b"}]
    live = [{"method": "GET", "path": "/a"}, {"method": "DELETE", "path": "/c"}]
    diff = diff_openapi_operations(baseline, live)
    assert diff["has_drift"] is True
    assert diff["added"] == ["DELETE /c"]
    assert diff["removed"] == ["POST /b"]


def test_proactive_monitor_detects_latency_forecast_and_schema_drift(tmp_path: Path) -> None:
    ws = tmp_path / "sut"
    ws.mkdir()
    (ws / "docker-compose.yml").write_text("services:\n  api:\n    image: alpine\n", encoding="utf-8")
    ops_store = OpsStore(tmp_path / "ops")
    projects = ApiProjectStore(tmp_path)
    proj = projects.create_project(name="store-api", base_url="http://127.0.0.1:8100")
    projects.update_project(proj["id"], {"operations": [{"method": "GET", "path": "/healthz"}]})

    svc = ops_store.create_service(
        name="store",
        workspace_path=str(ws),
        health_url="http://127.0.0.1:8100/healthz",
        openapi_url="http://127.0.0.1:8100/api/schema/",
        api_project_id=proj["id"],
        sla_latency_ms=200,
    )
    for lat in (50, 120, 260):
        ops_store.append_signal(
            SignalEvent(
                signal_id=f"sig_{lat}",
                service_id=svc.service_id,
                source="http_probe",
                severity="info",
                summary="probe",
                metric_value=float(lat),
                ts=utc_now(),
            )
        )
    mon = ProactiveMonitor(store=ops_store, runtime=_FakeRuntime(), telemetry=_LiveTelemetry(extra_path=True), projects=projects)
    forecast = mon.forecast_anomalies(svc.service_id)
    assert forecast["at_risk"] is True

    drift = mon.check_schema_drift(svc.service_id)
    assert drift["has_drift"] is True
    assert drift["added"] == ["POST /api/v1/new-endpoint"]


def test_overview_and_inspect_routes(tmp_path: Path) -> None:
    ws = tmp_path / "sut"
    ws.mkdir()
    (ws / "docker-compose.yml").write_text("services:\n  api:\n    image: alpine\n", encoding="utf-8")
    app = build_pes(tmp_path / "data", model=NoModel(), with_mcp=False)
    app.proactive_monitor.runtime = _FakeRuntime()  # type: ignore[union-attr]
    app.proactive_monitor.telemetry = _LiveTelemetry()  # type: ignore[union-attr]
    client = TestClient(create_app(app))

    svc_id = client.post(
        "/api/ops/services",
        json={"name": "store", "workspace_path": str(ws), "health_url": "http://127.0.0.1:8100/healthz"},
    ).json()["service_id"]
    ins = client.post(f"/api/ops/services/{svc_id}/inspect")
    assert ins.status_code == 200
    assert ins.json()["healthy"] is True

    ov = client.get("/api/ops/overview")
    assert ov.status_code == 200
    assert ov.json()["services_total"] == 1


def test_drift_returns_400_instead_of_500_when_target_unreachable(tmp_path: Path) -> None:
    import httpx

    class _UnreachableTelemetry(_LiveTelemetry):
        def fetch_schema(self, url: str, *, timeout_s: float = 10.0) -> str:
            raise httpx.ConnectError("connection refused")

    ws = tmp_path / "sut"
    ws.mkdir()
    (ws / "docker-compose.yml").write_text("services:\n  api:\n    image: alpine\n", encoding="utf-8")
    app = build_pes(tmp_path / "data", model=NoModel(), with_mcp=False)
    app.proactive_monitor.telemetry = _UnreachableTelemetry()  # type: ignore[union-attr]
    client = TestClient(create_app(app))

    svc_id = client.post(
        "/api/ops/services",
        json={"name": "store", "workspace_path": str(ws), "openapi_url": "http://127.0.0.1:8100/api/schema/"},
    ).json()["service_id"]
    resp = client.post(f"/api/ops/services/{svc_id}/drift")
    assert resp.status_code == 400
    assert "无法拉取线上 OpenAPI 契约" in resp.json()["detail"]
