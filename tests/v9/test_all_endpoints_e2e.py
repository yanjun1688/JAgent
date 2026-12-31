"""全量后端 HTTP 接口 E2E 闭环测试：覆盖 100% 已注册业务路由（含正反向场景）。"""

from __future__ import annotations

import json
import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from jagent.pes.contracts import EventType
from jagent.pes.harness.writer import Writer
from jagent.pes.ops.ports import RuntimeCommandResult
from jagent.pes.ports import ModelReply
from jagent.pes.wiring import build_pes, create_app


class _E2EStubModel:
    def __init__(self) -> None:
        self._chat_step = 0

    def complete(
        self,
        *,
        system: str,
        prompt: str,
        temperature: float = 0.0,
        thinking: str | None = None,
    ) -> ModelReply:
        if "API 测试工程师" in system:
            return ModelReply(
                text=json.dumps(
                    [
                        {
                            "operation_id": "health",
                            "name": "GET /health",
                            "category": "positive",
                            "method": "GET",
                            "path": "/health",
                            "assertions": [{"type": "status_in", "expected": [200]}],
                        },
                        {
                            "operation_id": "create_item",
                            "name": "POST /items",
                            "category": "positive",
                            "method": "POST",
                            "path": "/items",
                            "body": {"name": "widget"},
                            "is_write": True,
                            "assertions": [{"type": "status_in", "expected": [200, 201]}],
                        },
                    ]
                )
            )
        if "端到端业务链路" in system:
            return ModelReply(
                text=json.dumps(
                    [
                        {
                            "operation_id": "health",
                            "name": "Flow health",
                            "category": "positive",
                            "method": "GET",
                            "path": "/health",
                            "assertions": [{"type": "status_in", "expected": [200]}],
                        }
                    ]
                )
            )
        if "SRE" in system:
            return ModelReply(
                text=json.dumps(
                    {
                        "plain_summary": "模拟根因总结",
                        "blast_radius": "single-service",
                        "root_causes": [{"rank": 1, "cause": "high latency", "confidence": 0.9, "evidence": "probe"}],
                        "proposed_runbook": {"runbook_id": "health_check", "params": {}, "reason": "verify"},
                    }
                )
            )
        if "Copilot" in system:
            self._chat_step += 1
            if self._chat_step == 1:
                return ModelReply(text=json.dumps({"action": "call_tool", "tool": "ops_overview", "args": {}}))
            return ModelReply(text=json.dumps({"action": "final", "reply": "已完成巡检汇总。"}, ensure_ascii=False))
        return ModelReply(text="诊断建议：检查服务健康探针与上游超时。")


class _FakeOpsRuntime:
    def compose_up(self, workspace: Path, compose_file: str = "docker-compose.yml", *, build: bool = True) -> RuntimeCommandResult:
        return RuntimeCommandResult(ok=True, exit_code=0, stdout="deployed", stderr="")

    def compose_down(self, workspace: Path, compose_file: str = "docker-compose.yml", *, volumes: bool = False) -> RuntimeCommandResult:
        return RuntimeCommandResult(ok=True, exit_code=0, stdout="down", stderr="")

    def compose_restart(self, workspace: Path, compose_file: str = "docker-compose.yml", *, service: str = "") -> RuntimeCommandResult:
        return RuntimeCommandResult(ok=True, exit_code=0, stdout="restarted", stderr="")

    def container_status(self, workspace: Path, compose_file: str = "docker-compose.yml") -> RuntimeCommandResult:
        return RuntimeCommandResult(ok=True, exit_code=0, stdout="api running (healthy)", stderr="")

    def container_logs(self, workspace: Path, compose_file: str = "docker-compose.yml", *, tail: int = 80) -> RuntimeCommandResult:
        return RuntimeCommandResult(ok=True, exit_code=0, stdout="api | listening on 8080", stderr="")

    def exec_in_container(
        self, workspace: Path, compose_file: str = "docker-compose.yml", *, service: str, cmd: tuple[str, ...]
    ) -> RuntimeCommandResult:
        return RuntimeCommandResult(ok=True, exit_code=0, stdout="ok", stderr="")


class _FakeTelemetry:
    def probe_http(self, url: str, *, timeout_s: float = 5.0) -> dict[str, Any]:
        return {"ok": True, "status_code": 200, "latency_ms": 12.0, "error": ""}

    def fetch_schema(self, url: str, *, timeout_s: float = 10.0) -> str:
        return json.dumps(
            {
                "openapi": "3.0.3",
                "info": {"title": "Target", "version": "1.0.0"},
                "paths": {
                    "/health": {"get": {"operationId": "health", "responses": {"200": {"description": "ok"}}}},
                    "/items": {"post": {"operationId": "create_item", "responses": {"201": {"description": "created"}}}},
                },
            }
        )


class _TargetHandler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:  # noqa: N802
        if self.path == "/openapi.json":
            spec = {
                "openapi": "3.0.3",
                "info": {"title": "Target", "version": "1.0.0"},
                "paths": {
                    "/health": {"get": {"operationId": "health", "responses": {"200": {"description": "ok"}}}},
                    "/items": {"post": {"operationId": "create_item", "responses": {"201": {"description": "created"}}}},
                },
            }
            body = json.dumps(spec).encode("utf-8")
        elif self.path.endswith("/models"):
            body = json.dumps({"data": [{"id": "mock-1"}]}).encode("utf-8")
        else:
            body = json.dumps({"ok": True}).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self) -> None:  # noqa: N802
        length = int(self.headers.get("Content-Length") or 0)
        if length:
            self.rfile.read(length)
        if "chat/completions" in self.path:
            body = json.dumps({"choices": [{"message": {"content": "ok"}}]}).encode("utf-8")
            self.send_response(200)
        elif self.path == "/":
            body = json.dumps(
                {
                    "jsonrpc": "2.0",
                    "id": 1,
                    "result": {
                        "protocolVersion": "2024-11-05",
                        "capabilities": {},
                        "serverInfo": {"name": "mock", "version": "1.0"},
                    },
                }
            ).encode("utf-8")
            self.send_response(200)
        else:
            body = json.dumps({"id": 1, "created": True}).encode("utf-8")
            self.send_response(201)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        return


@pytest.fixture()
def target_url() -> Iterator[str]:
    server = ThreadingHTTPServer(("127.0.0.1", 0), _TargetHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}"
    finally:
        server.shutdown()
        server.server_close()


def _exercise_platform_and_studio(
    client: TestClient, app: Any, stub_model: Any, target_url: str, hit: set[tuple[str, str]]
) -> tuple[str, str]:
    def call(method: str, path: str, **kwargs: Any) -> Any:
        hit.add((method, path))
        return getattr(client, method.lower())(path, **kwargs)

    def call_t(method: str, template: str, actual: str, **kwargs: Any) -> Any:
        hit.add((method, template))
        return getattr(client, method.lower())(actual, **kwargs)

    assert call("GET", "/healthz").status_code == 200
    assert call("GET", "/api/logs").status_code == 200
    assert call_t("GET", "/api/artifacts/{artifact_id}", f"/api/artifacts/{'0' * 64}").status_code == 404

    # LLM Providers
    assert call("GET", "/api/llm-providers").status_code == 200
    prov = call(
        "POST",
        "/api/llm-providers",
        json={"name": "Mock", "provider_type": "custom", "base_url": target_url, "api_key": "sk-test", "model": "mock-1"},
    )
    assert prov.status_code == 200
    pid_llm = prov.json()["id"]
    assert call_t("PUT", "/api/llm-providers/{provider_id}", f"/api/llm-providers/{pid_llm}", json={"name": "Mock2", "provider_type": "custom", "base_url": target_url, "api_key": "sk-test", "model": "mock-1"}).status_code == 200
    assert call_t("POST", "/api/llm-providers/{provider_id}/default", f"/api/llm-providers/{pid_llm}/default").status_code == 200
    assert call_t("POST", "/api/llm-providers/{provider_id}/test", f"/api/llm-providers/{pid_llm}/test").status_code == 200
    assert call_t("DELETE", "/api/llm-providers/{provider_id}", f"/api/llm-providers/{pid_llm}").status_code == 200
    app.model = stub_model
    app.incident_engine.model = stub_model
    app.copilot_engine.model = stub_model

    # Environments & Credentials
    assert call("GET", "/api/credentials").status_code == 200
    assert call("POST", "/api/credentials", json={"cred_id": "c1", "name": "C1", "scheme": "bearer", "secret": "tok"}).status_code == 200
    assert call_t("PUT", "/api/credentials/{cred_id}", "/api/credentials/c1", json={"name": "C1b", "scheme": "bearer"}).status_code == 200
    assert call("GET", "/api/environments").status_code == 200
    assert call("POST", "/api/environments", json={"env_id": "e1", "name": "E1", "base_url": target_url}).status_code == 200
    assert call_t("PUT", "/api/environments/{env_id}", "/api/environments/e1", json={"name": "E1b", "base_url": target_url}).status_code == 200
    assert call_t("POST", "/api/environments/{env_id}/activate", "/api/environments/e1/activate").status_code == 200
    assert call_t("POST", "/api/environments/{env_id}/ping", "/api/environments/e1/ping").status_code == 200
    assert call_t("POST", "/api/environments/{env_id}/start", "/api/environments/e1/start").status_code == 400
    probe_all = call("POST", "/api/environments/probe-all")
    assert probe_all.status_code == 200
    assert {"ok", "online", "offline", "total"}.issubset(probe_all.json().keys())
    assert call_t("POST", "/api/environments/{env_id}/deactivate", "/api/environments/e1/deactivate").status_code == 200
    assert call("POST", "/api/environments/deactivate").status_code == 200
    assert call_t("DELETE", "/api/environments/{env_id}", "/api/environments/e1").status_code == 200
    assert call_t("DELETE", "/api/credentials/{cred_id}", "/api/credentials/c1").status_code == 200

    # API Studio
    assert call("GET", "/api/studio/projects").status_code == 200
    proj = call("POST", "/api/studio/projects", json={"name": "Store", "base_url": target_url}).json()
    proj_id = proj["id"]
    assert call_t("GET", "/api/studio/projects/{project_id}", f"/api/studio/projects/{proj_id}").status_code == 200
    assert call_t("POST", "/api/studio/projects/{project_id}/import-spec", f"/api/studio/projects/{proj_id}/import-spec", json={"mode": "url", "url": f"{target_url}/openapi.json"}).status_code == 200
    assert call_t("POST", "/api/studio/projects/{project_id}/compliance", f"/api/studio/projects/{proj_id}/compliance").status_code == 200
    cases = call_t("POST", "/api/studio/projects/{project_id}/generate-cases", f"/api/studio/projects/{proj_id}/generate-cases", json={}).json()["cases"]
    assert call_t("POST", "/api/studio/projects/{project_id}/generate-flow", f"/api/studio/projects/{proj_id}/generate-flow", json={}).status_code == 200
    assert call_t("PUT", "/api/studio/projects/{project_id}/cases", f"/api/studio/projects/{proj_id}/cases", json={"cases": cases}).status_code == 200
    assert call_t("GET", "/api/studio/projects/{project_id}/cases", f"/api/studio/projects/{proj_id}/cases").status_code == 200
    assert call_t("POST", "/api/studio/projects/{project_id}/plan-run", f"/api/studio/projects/{proj_id}/plan-run", json={"require_write_approval": True}).status_code == 200
    run_doc = call_t("POST", "/api/studio/projects/{project_id}/runs", f"/api/studio/projects/{proj_id}/runs", json={"require_write_approval": True}).json()
    run_id = run_doc["run_id"]
    assert call_t("GET", "/api/studio/projects/{project_id}/runs", f"/api/studio/projects/{proj_id}/runs").status_code == 200
    assert call_t("GET", "/api/studio/runs/{run_id}", f"/api/studio/runs/{run_id}").status_code == 200
    assert call_t("POST", "/api/studio/runs/{run_id}/decision", f"/api/studio/runs/{run_id}/decision", json={"decision": "approve"}).status_code == 200
    assert call_t("POST", "/api/studio/runs/{run_id}/fork", f"/api/studio/runs/{run_id}/fork", json={"from_step_index": 0}).status_code == 200
    assert call_t("POST", "/api/studio/runs/{run_id}/diagnose", f"/api/studio/runs/{run_id}/diagnose").status_code == 200
    assert call_t("GET", "/api/studio/runs/{run_id}/report", f"/api/studio/runs/{run_id}/report").status_code == 200
    return proj_id, run_id


def _exercise_ops_and_copilot(
    client: TestClient, target_url: str, ws: Path, proj_id: str, hit: set[tuple[str, str]]
) -> None:
    def call(method: str, path: str, **kwargs: Any) -> Any:
        hit.add((method, path))
        return getattr(client, method.lower())(path, **kwargs)

    def call_t(method: str, template: str, actual: str, **kwargs: Any) -> Any:
        hit.add((method, template))
        return getattr(client, method.lower())(actual, **kwargs)

    assert call("GET", "/api/ops/overview").status_code == 200
    assert call("GET", "/api/ops/services").status_code == 200
    svc = call("POST", "/api/ops/services", json={"name": "store", "workspace_path": str(ws), "base_url": target_url, "health_url": f"{target_url}/health", "openapi_url": f"{target_url}/openapi.json", "api_project_id": proj_id}).json()
    svc_id = svc["service_id"]
    assert call_t("PUT", "/api/ops/services/{service_id}", f"/api/ops/services/{svc_id}", json={"name": "store2", "workspace_path": str(ws), "base_url": target_url, "health_url": f"{target_url}/health", "openapi_url": f"{target_url}/openapi.json", "api_project_id": proj_id}).status_code == 200
    assert call_t("POST", "/api/ops/services/{service_id}/inspect", f"/api/ops/services/{svc_id}/inspect").status_code == 200
    assert call_t("POST", "/api/ops/services/{service_id}/drift", f"/api/ops/services/{svc_id}/drift").status_code == 200
    assert call_t("GET", "/api/ops/services/{service_id}/signals", f"/api/ops/services/{svc_id}/signals").status_code == 200
    assert call("GET", "/api/ops/runbooks").status_code == 200
    ex = call("POST", "/api/ops/executions", json={"service_id": svc_id, "runbook_id": "restart_service"}).json()
    ex_id = ex["exec_id"]
    assert call("GET", "/api/ops/executions").status_code == 200
    assert call_t("GET", "/api/ops/executions/{exec_id}", f"/api/ops/executions/{ex_id}").status_code == 200
    assert call_t("POST", "/api/ops/executions/{exec_id}/decision", f"/api/ops/executions/{ex_id}/decision", json={"decision": "approve"}).status_code == 200
    assert call("GET", "/api/ops/incidents").status_code == 200
    inc = call("POST", "/api/ops/incidents", json={"service_id": svc_id, "title": "Latency"}).json()
    inc_id = inc["incident_id"]
    assert call_t("GET", "/api/ops/incidents/{incident_id}", f"/api/ops/incidents/{inc_id}").status_code == 200
    assert call_t("POST", "/api/ops/incidents/{incident_id}/investigate", f"/api/ops/incidents/{inc_id}/investigate").status_code == 200
    assert call_t("POST", "/api/ops/incidents/{incident_id}/remediate", f"/api/ops/incidents/{inc_id}/remediate").status_code == 200
    assert call_t("POST", "/api/ops/incidents/{incident_id}/resolve", f"/api/ops/incidents/{inc_id}/resolve").status_code == 200
    assert call_t("DELETE", "/api/ops/incidents/{incident_id}", f"/api/ops/incidents/{inc_id}").status_code == 200
    assert call_t("DELETE", "/api/ops/services/{service_id}", f"/api/ops/services/{svc_id}").status_code == 200
    assert call_t("DELETE", "/api/studio/projects/{project_id}", f"/api/studio/projects/{proj_id}").status_code == 200

    # Copilot + Context
    assert call("POST", "/api/environments/deactivate").status_code == 200
    assert call("GET", "/api/copilot/tools").status_code == 200
    chat = call("POST", "/api/copilot/sessions", json={"title": "E2E"}).json()
    chat_id = chat["session_id"]
    assert call("GET", "/api/copilot/sessions").status_code == 200
    assert call_t("POST", "/api/copilot/sessions/{session_id}/messages", f"/api/copilot/sessions/{chat_id}/messages", json={"content": "检查运维总览"}).status_code == 200
    assert call_t("POST", "/api/copilot/sessions/{session_id}/messages/stream", f"/api/copilot/sessions/{chat_id}/messages/stream", json={"content": "再次汇总"}).status_code == 200
    assert call_t("GET", "/api/copilot/sessions/{session_id}", f"/api/copilot/sessions/{chat_id}").status_code == 200
    assert call("GET", "/api/context/sessions").status_code == 200
    assert call_t("GET", "/api/context/sessions/{session_id}/inspect", f"/api/context/sessions/{chat_id}/inspect").status_code == 200
    assert call_t("POST", "/api/context/sessions/{session_id}/compact", f"/api/context/sessions/{chat_id}/compact").status_code == 200
    assert call_t("DELETE", "/api/copilot/sessions/{session_id}", f"/api/copilot/sessions/{chat_id}").status_code == 200


def test_all_backend_endpoints_e2e(tmp_path: Path, target_url: str) -> None:
    ws = tmp_path / "sut"
    ws.mkdir()
    (ws / "docker-compose.yml").write_text("services:\n  api:\n    image: alpine\n", encoding="utf-8")

    stub_model = _E2EStubModel()
    app = build_pes(tmp_path / "data", model=stub_model, with_mcp=False)
    assert app.runbook_engine is not None and app.incident_engine is not None and app.proactive_monitor is not None
    fake_rt = _FakeOpsRuntime()
    fake_tel = _FakeTelemetry()
    app.runbook_engine.runtime = fake_rt
    app.runbook_engine.telemetry = fake_tel
    app.incident_engine.runtime = fake_rt
    app.incident_engine.telemetry = fake_tel
    app.proactive_monitor.runtime = fake_rt
    app.proactive_monitor.telemetry = fake_tel
    writer = Writer(app.store, session_id="e2e")
    writer.emit(EventType.RUN_STARTED, {"run_id": "req_e2e", "kind": "api_studio", "env": {}})
    writer.emit(EventType.RUN_COMPLETED, {"result": {"verdict": "completed", "summary": {"conclusion": "ok"}}}, run_id="req_e2e")

    api = create_app(app)
    client = TestClient(api)
    hit: set[tuple[str, str]] = set()

    proj_id, _run_id = _exercise_platform_and_studio(client, app, stub_model, target_url, hit)
    _exercise_ops_and_copilot(client, target_url, ws, proj_id, hit)

    for method, path in [
        ("GET", "/api/runs"),
        ("GET", "/api/analytics/activity"),
        ("GET", "/api/workbench/summary"),
    ]:
        hit.add((method, path))
        assert client.get(path).status_code == 200

    for template, actual in [
        ("/runs/{run_id}", "/runs/req_e2e"),
        ("/api/runs/{run_id}/console", "/api/runs/req_e2e/console"),
        ("/api/runs/{run_id}/export", "/api/runs/req_e2e/export"),
        ("/api/runs/{run_id}/verify", "/api/runs/req_e2e/verify"),
    ]:
        hit.add(("GET", template))
        assert client.get(actual).status_code == 200

    registered = {
        (m, r.path)  # type: ignore[attr-defined]
        for r in api.routes
        if hasattr(r, "methods") and r.path not in ("/{full_path:path}", "/api/logs/stream")  # type: ignore[attr-defined]
        for m in r.methods  # type: ignore[attr-defined]
    }
    missing = sorted(registered - hit)
    assert not missing, f"未覆盖到的后端接口: {missing}"
