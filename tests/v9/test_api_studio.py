"""API Studio 端到端测试：OpenAPI 解析、合规审计、用例生成、HITL 门禁、分叉重跑与验真报告。"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from jagent.pes.api_studio import (
    ApiProjectStore,
    generate_test_cases,
    parse_openapi_spec,
    run_compliance_audit,
)
from jagent.pes.api_studio_runner import (
    ApiStudioRunner,
    build_execution_plan,
    diagnose_run,
    render_verification_report,
)
from jagent.pes.auth import CredentialStore
from jagent.pes.harness.store import EventStore
from jagent.pes.ports import ModelReply, NoModel
from jagent.pes.wiring import build_pes, create_app

STORE_SPEC_PATH = Path(r"D:\Project\JAgent_store\openapi.yaml")


class _ScriptedStudioModel:
    def __init__(self, reply_text: str) -> None:
        self._reply = reply_text

    def complete(self, **kwargs: Any) -> ModelReply:
        return ModelReply(text=self._reply, tokens_in=10, tokens_out=20)


def test_parse_real_store_openapi_26_operations() -> None:
    if not STORE_SPEC_PATH.exists():
        return
    try:
        raw = STORE_SPEC_PATH.read_text(encoding="utf-8")
    except OSError:
        pytest.skip("sandbox cannot read external JAgent_store/openapi.yaml")
    parsed = parse_openapi_spec(raw)
    ops = parsed["operations"]
    assert len(ops) == 26
    paths = {(o["method"], o["path"]) for o in ops}
    assert ("GET", "/api/v1/categories") in paths
    assert ("GET", "/api/v1/cart") in paths
    assert ("DELETE", "/api/v1/cart/items/{item_id}") in paths


def test_compliance_audit_and_four_category_case_generation(tmp_path: Path) -> None:
    raw_spec = json.dumps(
        {
            "openapi": "3.0.3",
            "info": {"title": "Demo Store", "version": "1.0.0"},
            "servers": [{"url": "http://127.0.0.1:8100"}],
            "paths": {
                "/api/auth/login/": {
                    "post": {
                        "operationId": "auth_login",
                        "summary": "登录获取 JWT",
                        "requestBody": {
                            "required": True,
                            "content": {
                                "application/json": {
                                    "schema": {
                                        "type": "object",
                                        "properties": {
                                            "username": {"type": "string"},
                                            "password": {"type": "string"},
                                        },
                                    }
                                }
                            },
                        },
                        "responses": {"200": {"description": "OK"}},
                    }
                },
                "/api/orders/": {
                    "post": {
                        "operationId": "orders_create",
                        "summary": "创建订单",
                        "security": [{"bearerAuth": []}],
                        "responses": {"201": {"description": "Created"}},
                    }
                },
            },
        }
    )
    parsed = parse_openapi_spec(raw_spec)
    store = ApiProjectStore(tmp_path / "studio")
    proj = store.create_project(name="Store", base_url="http://127.0.0.1:8100")
    proj = store.update_project(proj["id"], parsed)

    report = run_compliance_audit(
        proj,
        model=_ScriptedStudioModel("建议为登录接口补充 401 响应示例。"),
    )
    assert report["total_operations"] == 2
    assert 0 <= report["score"] <= 100
    assert "401" in report["llm_notes"]

    cases = generate_test_cases(
        proj,
        categories=["positive", "negative", "boundary", "security"],
        model=None,
    )
    cats = {c["category"] for c in cases}
    assert {"positive", "negative", "boundary", "security"}.issubset(cats)


def test_runner_hitl_fork_and_event_audit(tmp_path: Path, monkeypatch: Any) -> None:
    projects = ApiProjectStore(tmp_path / "studio")
    events = EventStore(tmp_path / "events")
    creds = CredentialStore(tmp_path / "creds.json", env={})
    creds.upsert(
        cred_id="store-api-key",
        name="store-api-key",
        scheme="header",
        secret="secret-header-token-xyz",
        header_name="X-Api-Key",
    )
    cred_id = "store-api-key"

    proj = projects.create_project(
        name="Store Verify",
        base_url="http://127.0.0.1:8100",
        credential_id=cred_id,
    )

    cases = [
        {
            "id": "c_login",
            "operation_id": "auth_login",
            "name": "登录",
            "category": "positive",
            "method": "POST",
            "path": "/api/auth/login/",
            "body": {"username": "alice", "password": "pw"},
            "requires_auth": False,
            "is_write": True,
            "depends_on": [],
            "extract": {"access_token": "$.access"},
            "assertions": [{"type": "status_in", "expected": [200]}],
            "enabled": True,
        },
        {
            "id": "c_cart",
            "operation_id": "cart_add",
            "name": "加购",
            "category": "positive",
            "method": "POST",
            "path": "/api/cart/items/",
            "headers": {"Authorization": "Bearer {{access_token}}"},
            "body": {"product_id": 9999, "quantity": 1},
            "requires_auth": True,
            "is_write": True,
            "depends_on": ["c_login"],
            "extract": {},
            "assertions": [{"type": "status_in", "expected": [200, 201]}],
            "enabled": True,
        },
    ]

    def _handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/auth/login/":
            return httpx.Response(200, json={"access": "jwt-tok-123"})
        if request.url.path == "/api/cart/items/":
            assert request.headers.get("X-Api-Key") == "secret-header-token-xyz"
            assert request.headers.get("Authorization") == "Bearer jwt-tok-123"
            payload = json.loads(request.content.decode("utf-8"))
            if payload.get("product_id") == 9999:
                return httpx.Response(400, json={"detail": "product not found", "echo": "secret-header-token-xyz"})
            return httpx.Response(201, json={"id": 42, "product_id": payload["product_id"]})
        return httpx.Response(404, json={"detail": "not found"})

    transport = httpx.MockTransport(_handler)
    real_client_cls = httpx.Client

    def _patched_client(*args: Any, **kwargs: Any) -> httpx.Client:
        kwargs["transport"] = transport
        return real_client_cls(*args, **kwargs)

    monkeypatch.setattr("jagent.pes.api_studio_runner.httpx.Client", _patched_client)

    runner = ApiStudioRunner(projects=projects, store=events, credentials=creds)
    plan = build_execution_plan(cases, base_url="http://127.0.0.1:8100")
    assert [s["case_id"] for s in plan] == ["c_login", "c_cart"]

    run1 = runner.start_run(
        proj["id"],
        base_url="http://127.0.0.1:8100",
        cases=cases,
        credential_id=cred_id,
        require_write_approval=True,
    )
    assert run1["status"] == "waiting_human"
    assert run1["pending_approval"]["step_index"] == 0

    run1 = runner.decide_run(run1["run_id"], decision="approve")
    assert run1["status"] == "waiting_human"
    assert run1["pending_approval"]["step_index"] == 1

    run1 = runner.decide_run(run1["run_id"], decision="approve")
    assert run1["status"] == "failed"
    assert run1["steps"][1]["status"] == "failed"
    assert run1["steps"][1]["status_code"] == 400
    assert "secret-header-token-xyz" not in run1["steps"][1]["response_excerpt"]
    assert "***" in run1["steps"][1]["response_excerpt"]

    # Fork from failed step 1 with valid product_id (modified write payload requires fresh HITL approval)
    run2 = runner.fork_run(
        run1["run_id"],
        from_step_index=1,
        overrides={"body": {"product_id": 1, "quantity": 1}},
    )
    assert run2["status"] == "waiting_human"
    run2 = runner.decide_run(run2["run_id"], decision="approve")
    assert run2["status"] == "completed"
    assert run2["parent_run_id"] == run1["run_id"]
    assert run2["steps"][1]["status"] == "passed"
    assert run2["audit_digest"]

    ev_types = [e.type.name for e in events.read(session_id=f"api_studio:{proj['id']}")]
    assert "RUN_STARTED" in ev_types
    assert "PLAN_FROZEN" in ev_types
    assert "APPROVAL_REQUESTED" in ev_types
    assert "APPROVAL_RESOLVED" in ev_types
    assert "RUN_COMPLETED" in ev_types

    diag = diagnose_run(run1, model=_ScriptedStudioModel("第2步 product_id=9999 不存在，导致 400。"))
    assert "9999" in diag
    md = render_verification_report(proj, run2)
    assert "发版验真报告" in md
    assert run2["audit_digest"] in md


def test_studio_http_routes_end_to_end(tmp_path: Path) -> None:
    pes = build_pes(tmp_path / "ws", model=NoModel(), with_mcp=False)
    api = create_app(pes)
    client = TestClient(api)

    p = client.post("/api/studio/projects", json={"name": "Demo", "base_url": "http://127.0.0.1:8100"})
    assert p.status_code == 200
    pid = p.json()["id"]

    spec = {
        "openapi": "3.0.3",
        "info": {"title": "Demo", "version": "0.1.0"},
        "paths": {"/healthz": {"get": {"operationId": "health", "responses": {"200": {"description": "ok"}}}}},
    }
    imp = client.post(
        f"/api/studio/projects/{pid}/import-spec",
        json={"mode": "paste", "content": json.dumps(spec)},
    )
    assert imp.status_code == 200
    assert len(imp.json()["operations"]) == 1

    comp = client.post(f"/api/studio/projects/{pid}/compliance")
    assert comp.status_code == 200
    assert "score" in comp.json()

    gen = client.post(f"/api/studio/projects/{pid}/generate-cases", json={})
    assert gen.status_code == 200
    cases = gen.json()["cases"]
    assert len(cases) >= 1

    save = client.put(f"/api/studio/projects/{pid}/cases", json={"cases": cases})
    assert save.status_code == 200

    plan = client.post(f"/api/studio/projects/{pid}/plan-run", json={})
    assert plan.status_code == 200
    assert len(plan.json()["steps"]) >= 1


def test_dynamic_placeholders_multi_role_and_ops_signal(tmp_path: Path, monkeypatch: Any) -> None:
    ws = tmp_path / "sut"
    ws.mkdir()
    (ws / "docker-compose.yml").write_text("services:\n  api:\n    image: alpine\n", encoding="utf-8")

    pes = build_pes(tmp_path / "data", with_mcp=False)
    svc = pes.ops_store.create_service(name="store", workspace_path=str(ws))  # type: ignore[union-attr]
    pes.credentials.upsert(cred_id="default-tok", name="default-tok", scheme="bearer", secret="default-secret-999")
    proj = pes.api_projects.create_project(  # type: ignore[union-attr]
        name="store-api",
        base_url="http://127.0.0.1:8100",
        credential_id="default-tok",
        service_id=svc.service_id,
    )

    seen_auth: list[str] = []

    def handler(req: httpx.Request) -> httpx.Response:
        seen_auth.append(req.headers.get("authorization", ""))
        if req.url.path == "/public":
            return httpx.Response(401, json={"error": {"code": "not_authenticated"}})
        if req.url.path == "/login":
            body = json.loads(req.content)
            assert "@example.com" in body["email"]
            return httpx.Response(200, json={"access": "admin-jwt-123", "items": [1, 2, 3], "count": 5})
        if req.url.path == "/admin":
            assert req.headers.get("authorization") == "Bearer admin-jwt-123"
            assert req.headers.get("idempotency-key", "") != ""
            return httpx.Response(200, json={"role": "admin", "status": "shipped_ok"})
        return httpx.Response(404)

    transport = httpx.MockTransport(handler)
    orig_client = httpx.Client
    monkeypatch.setattr(
        "jagent.pes.api_studio_runner.httpx.Client",
        lambda **kw: orig_client(transport=transport, **kw),
    )

    cases = [
        {
            "id": "c_unauth",
            "name": "未认证返回401",
            "method": "GET",
            "path": "/public",
            "requires_auth": True,
            "skip_auth": True,
            "assertions": [{"type": "status_equals", "expected": 401}],
        },
        {
            "id": "c_login",
            "name": "管理员登录",
            "method": "POST",
            "path": "/login",
            "requires_auth": False,
            "body": {"email": "{{$random_email}}"},
            "extract": {"admin_token": "$.access"},
            "assertions": [
                {"type": "status_equals", "expected": 200},
                {"type": "json_path_gt", "path": "$.count", "expected": 3},
                {"type": "json_path_len_gte", "path": "$.items", "expected": 3},
            ],
        },
        {
            "id": "c_admin",
            "name": "管理员写操作",
            "method": "POST",
            "path": "/admin",
            "requires_auth": True,
            "depends_on": ["c_login"],
            "headers": {
                "Authorization": "Bearer {{admin_token}}",
                "Idempotency-Key": "{{$idempotency_key}}",
            },
            "assertions": [
                {"type": "status_in", "expected": [200]},
                {"type": "json_path_contains", "path": "$.status", "expected": "shipped"},
            ],
        },
    ]
    run_doc = pes.api_studio_runner.start_run(  # type: ignore[union-attr]
        proj["id"],
        base_url="http://127.0.0.1:8100",
        cases=cases,
        credential_id="default-tok",
        require_write_approval=False,
    )
    assert run_doc["status"] == "completed"
    assert seen_auth[0] == ""
    assert seen_auth[2] == "Bearer admin-jwt-123"
    signals = pes.ops_store.list_signals(service_id=svc.service_id)  # type: ignore[union-attr]
    assert any(s.source == "api_test" and "3/3" in s.summary for s in signals)


def test_generate_flow_endpoint(tmp_path: Path) -> None:
    pes = build_pes(tmp_path / "ws", model=NoModel(), with_mcp=False)
    client = TestClient(create_app(pes))
    pid = client.post("/api/studio/projects", json={"name": "FlowDemo"}).json()["id"]
    spec = {
        "openapi": "3.0.3",
        "info": {"title": "Flow", "version": "1.0"},
        "paths": {
            "/auth/login": {"post": {"operationId": "login", "responses": {"200": {"description": "ok"}}}},
            "/orders": {"post": {"operationId": "createOrder", "responses": {"201": {"description": "ok"}}}},
        },
    }
    client.post(f"/api/studio/projects/{pid}/import-spec", json={"mode": "paste", "content": json.dumps(spec)})
    resp = client.post(f"/api/studio/projects/{pid}/generate-flow", json={"goal": "登录并下单"})
    assert resp.status_code == 200
    assert len(resp.json()["cases"]) >= 2


def test_path_params_resolved_and_post_always_requires_write_approval(tmp_path: Path, monkeypatch: Any) -> None:
    pes = build_pes(tmp_path / "data", model=NoModel(), with_mcp=False)
    proj = pes.api_projects.create_project(name="PathTest", base_url="http://127.0.0.1:8100")  # type: ignore[union-attr]
    seen_paths: list[str] = []

    def handler(req: httpx.Request) -> httpx.Response:
        seen_paths.append(req.url.path)
        return httpx.Response(200, json={"ok": True})

    transport = httpx.MockTransport(handler)
    orig_client = httpx.Client
    monkeypatch.setattr(
        "jagent.pes.api_studio_runner.httpx.Client",
        lambda **kw: orig_client(transport=transport, **kw),
    )

    cases = [
        {"id": "c1", "method": "GET", "path": "/items/{id}", "assertions": [{"type": "status_equals", "expected": 200}]},
        {"id": "c2", "method": "POST", "path": "/healthz", "is_write": False},
    ]
    run1 = pes.api_studio_runner.start_run(  # type: ignore[union-attr]
        proj["id"],
        base_url="http://127.0.0.1:8100",
        cases=cases,
        require_write_approval=True,
    )
    assert seen_paths == ["/items/1"]
    assert run1["status"] == "waiting_human"
    assert run1["pending_approval"]["method"] == "POST"
