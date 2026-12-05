"""V8 测试平台 HTTP 路由：只测不依赖真实模型的 Spec/Plan 草案链路。"""

from __future__ import annotations

import json

from fastapi.testclient import TestClient

from jagent.api.app import create_app

OPENAPI = {
    "openapi": "3.0.0",
    "info": {"title": "Demo", "version": "1"},
    "paths": {
        "/healthz": {
            "get": {
                "operationId": "health",
                "responses": {"200": {"description": "ok"}},
            }
        }
    },
}


def test_spec_design_and_plan_routes(tmp_path):
    client = TestClient(create_app(root=tmp_path))
    created = client.post(
        "/api/specs",
        json={
            "content": json.dumps(OPENAPI),
            "name": "Demo",
            "env_id": "demo",
            "business_rules": "健康检查必须 200。",
        },
    )
    assert created.status_code == 200
    spec = created.json()["spec"]
    assert spec["operation_count"] == 1

    rules = client.get(f"/api/specs/{spec['spec_id']}/business-rules")
    assert rules.status_code == 200
    assert "健康检查" in rules.json()["business_rules"]

    updated = client.put(
        f"/api/specs/{spec['spec_id']}/business-rules",
        json={"business_rules": "健康检查必须返回 200，且 body.status == ok。"},
    )
    assert updated.status_code == 200
    assert "健康检查必须返回 200" in client.get(f"/api/specs/{spec['spec_id']}/business-rules").json()["business_rules"]

    design = client.post(
        "/api/test-plans/design",
        json={"spec_id": spec["spec_id"], "intent": "只读冒烟"},
    )
    assert design.status_code == 200
    plan = design.json()["plan"]
    assert plan["steps"][0]["assertions"][0]["target"] == "status"

    saved = client.post(
        "/api/test-plans",
        json={"spec_id": spec["spec_id"], "plan": plan},
    )
    assert saved.status_code == 200
    plan_id = saved.json()["plan"]["plan_id"]
    assert saved.json()["plan"]["status"] == "draft"

    approved = client.post(f"/api/test-plans/{plan_id}/approve")
    assert approved.status_code == 200
    assert approved.json()["plan"]["status"] == "approved"

    listed = client.get("/api/test-plans")
    assert listed.status_code == 200
    assert any(item["plan_id"] == plan_id for item in listed.json()["plans"])

    runs = client.get("/api/test-runs")
    assert runs.status_code == 200
