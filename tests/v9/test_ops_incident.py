"""非确定性故障调查引擎测试：信号聚合、证据时间线、BYO-LLM 根因排序、启发式降级与审批自愈。"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from jagent.pes.ops.incident import IncidentEngine
from jagent.pes.ops.models import SignalEvent, utc_now
from jagent.pes.ops.ports import RuntimeCommandResult
from jagent.pes.ops.runbooks import RunbookEngine
from jagent.pes.ops.store import OpsStore
from jagent.pes.ports import ModelReply, NoModel
from jagent.pes.wiring import build_pes, create_app


class _FakeRuntime:
    def compose_up(self, workspace: Path, compose_file: str, *, build: bool = True) -> RuntimeCommandResult:
        return RuntimeCommandResult(ok=True, exit_code=0, stdout="up", stderr="")

    def compose_down(self, workspace: Path, compose_file: str, *, volumes: bool = False) -> RuntimeCommandResult:
        return RuntimeCommandResult(ok=True, exit_code=0, stdout="down", stderr="")

    def compose_restart(self, workspace: Path, compose_file: str, *, service: str = "") -> RuntimeCommandResult:
        return RuntimeCommandResult(ok=True, exit_code=0, stdout="restarted", stderr="")

    def container_status(self, workspace: Path, compose_file: str) -> RuntimeCommandResult:
        return RuntimeCommandResult(ok=True, exit_code=0, stdout='[{"Name":"api","State":"exited"}]', stderr="")

    def container_logs(self, workspace: Path, compose_file: str, *, tail: int = 80) -> RuntimeCommandResult:
        return RuntimeCommandResult(ok=True, exit_code=0, stdout="ERROR OperationalError: database locked", stderr="")

    def exec_in_container(
        self, workspace: Path, compose_file: str, *, service: str, cmd: tuple[str, ...]
    ) -> RuntimeCommandResult:
        return RuntimeCommandResult(ok=True, exit_code=0, stdout="ok", stderr="")


class _FailingTelemetry:
    def probe_http(self, url: str, *, timeout_s: float = 5.0) -> dict[str, Any]:
        return {"url": url, "ok": False, "status_code": 503, "latency_ms": 2100, "body_preview": "db error"}

    def fetch_schema(self, url: str, *, timeout_s: float = 10.0) -> str:
        return "{}"


class _ScriptedIncidentModel:
    def complete(self, **kwargs: Any) -> ModelReply:
        return ModelReply(
            text=json.dumps(
                {
                    "plain_summary": "容器异常退出且 /healthz 返回 503，疑似数据库锁导致健康检查失败。",
                    "blast_radius": "影响所有下单与登录接口，预计 100% 请求受阻。",
                    "root_causes": [
                        {"rank": 1, "cause": "SQLite database locked", "confidence": 0.91, "evidence": "container_logs"},
                        {"rank": 2, "cause": "容器进程崩溃", "confidence": 0.72, "evidence": "container_status"},
                    ],
                    "proposed_runbook": {"runbook_id": "restart_service", "params": {}, "reason": "重启恢复连接"},
                }
            ),
            tokens_in=50,
            tokens_out=80,
        )


def _setup(tmp_path: Path, model: Any) -> tuple[OpsStore, RunbookEngine, IncidentEngine, str]:
    ws = tmp_path / "sut"
    ws.mkdir()
    (ws / "docker-compose.yml").write_text("services:\n  api:\n    image: alpine\n", encoding="utf-8")
    store = OpsStore(tmp_path / "ops")
    svc = store.create_service(
        name="store",
        workspace_path=str(ws),
        compose_file="docker-compose.yml",
        base_url="http://127.0.0.1:8100",
        health_url="http://127.0.0.1:8100/healthz",
    )
    store.append_signal(
        SignalEvent(
            signal_id="sig_api_fail",
            service_id=svc.service_id,
            source="api_test",
            severity="critical",
            summary="API 验真失败率 40%",
            ts=utc_now(),
        )
    )
    runtime = _FakeRuntime()
    telemetry = _FailingTelemetry()
    rb = RunbookEngine(store=store, runtime=runtime, telemetry=telemetry)
    engine = IncidentEngine(store=store, runtime=runtime, telemetry=telemetry, runbooks=rb, model=model)
    return store, rb, engine, svc.service_id


def test_incident_investigation_with_llm_and_approval_remediation(tmp_path: Path) -> None:
    store, rb, engine, svc_id = _setup(tmp_path, _ScriptedIncidentModel())
    inc = engine.create_incident(svc_id, title="Store 503 告警", severity="critical")
    investigated = engine.investigate(inc.incident_id)

    assert investigated.analysis_mode == "llm"
    assert investigated.status == "awaiting_approval"
    assert len(investigated.evidence_timeline) >= 4
    assert investigated.root_causes[0]["cause"] == "SQLite database locked"
    assert investigated.proposed_runbook["runbook_id"] == "restart_service"

    remediated = engine.remediate(inc.incident_id)
    assert remediated.remediation_exec_id.startswith("rb_")
    ex = store.get_execution(remediated.remediation_exec_id)
    assert ex is not None and ex.status == "pending_approval"

    rb.decide(ex.exec_id, decision="approve", comment="restart approved")
    resolved = engine.resolve(inc.incident_id)
    assert resolved.status == "resolved"


def test_incident_falls_back_to_heuristic_without_model(tmp_path: Path) -> None:
    _, _, engine, svc_id = _setup(tmp_path, NoModel())
    inc = engine.create_incident(svc_id, title="无模型调查", severity="warn")
    investigated = engine.investigate(inc.incident_id)

    assert investigated.analysis_mode == "heuristic"
    assert investigated.status == "awaiting_approval"
    assert len(investigated.root_causes) >= 1
    assert investigated.proposed_runbook["runbook_id"] in ("restart_service", "health_check")


def test_incident_http_routes_end_to_end(tmp_path: Path) -> None:
    ws = tmp_path / "sut"
    ws.mkdir()
    (ws / "docker-compose.yml").write_text("services:\n  api:\n    image: alpine\n", encoding="utf-8")
    app = build_pes(tmp_path / "data", model=_ScriptedIncidentModel(), with_mcp=False)
    app.runbook_engine.runtime = _FakeRuntime()  # type: ignore[union-attr]
    app.runbook_engine.telemetry = _FailingTelemetry()  # type: ignore[union-attr]
    app.incident_engine.runtime = _FakeRuntime()  # type: ignore[union-attr]
    app.incident_engine.telemetry = _FailingTelemetry()  # type: ignore[union-attr]
    client = TestClient(create_app(app))

    svc_id = client.post(
        "/api/ops/services",
        json={"name": "store", "workspace_path": str(ws), "health_url": "http://127.0.0.1:8100/healthz"},
    ).json()["service_id"]
    inc_id = client.post("/api/ops/incidents", json={"service_id": svc_id, "title": "Healthz 异常"}).json()["incident_id"]
    inv = client.post(f"/api/ops/incidents/{inc_id}/investigate")
    assert inv.status_code == 200
    assert inv.json()["analysis_mode"] == "llm"
    rem = client.post(f"/api/ops/incidents/{inc_id}/remediate")
    assert rem.status_code == 200
    assert rem.json()["remediation_exec_id"].startswith("rb_")

    deleted = client.delete(f"/api/ops/incidents/{inc_id}")
    assert deleted.status_code == 200
    assert client.get(f"/api/ops/incidents/{inc_id}").status_code == 404
