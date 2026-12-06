"""test.run 工具：把"跑测试"做成一个复合工具，而不是第二条执行环。

验证四件事：
1. 装得进：注册表里有它，且是只读工具；
2. 判得准：只读计划跑完返回结构化报告（status_verdict + 每条断言）；
3. 不改内核：工具合同只有 execution_only，不碰 verify/事件；
4. 边界诚实：写计划、未批准计划、不存在的计划都被拒。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import httpx

from jagent.adapters.test_tool import TEST_TOOL_NAME, test_run_bundles
from jagent.environments import AuthSpec, EnvRecord, save_environment
from jagent.testplatform.plans import fallback_design, normalize_plan, save_plan
from jagent.testplatform.specs import ingest_spec
from jagent.wiring import BuildOptions, build_app

OPENAPI: dict[str, Any] = {
    "openapi": "3.0.0",
    "info": {"title": "Demo", "version": "1"},
    "paths": {
        "/healthz": {"get": {"operationId": "health", "responses": {"200": {"description": "ok"}}}},
        "/api/v1/products": {"get": {"operationId": "list_products", "responses": {"200": {"description": "ok"}}}},
    },
}


def _env(root: Path) -> None:
    save_environment(
        root,
        EnvRecord(env_id="demo", name="Demo", base_url="http://demo.test", auth=AuthSpec(type="none", value="")),
    )


def _approved_readonly_plan(root: Path) -> str:
    meta = ingest_spec(root, content=json.dumps(OPENAPI), name="Demo API", env_id="demo")
    plan = fallback_design(root, spec_id=meta["spec_id"], intent="只读冒烟")
    plan["status"] = "approved"
    save_plan(root, plan)
    return str(plan["plan_id"])


def _tool(root: Path, transport: httpx.BaseTransport | None = None):
    (bundle,) = test_run_bundles(root, transport=transport)
    return bundle


def test_spec_is_readonly_and_does_not_claim_verification(tmp_path: Path) -> None:
    _env(tmp_path)
    bundle = _tool(tmp_path)
    spec = bundle.spec
    assert spec.name == TEST_TOOL_NAME == "test.run"
    assert spec.readonly is True
    assert spec.side_effect.value == "none"
    # 工具合同不冒充"测试通过"：测试结论是报告里的事实，不是合同后置条件。
    assert spec.postconditions == ()
    assert "status_verdict" in spec.observations


def test_rejects_empty_plan_id(tmp_path: Path) -> None:
    result = _tool(tmp_path).fn({"plan_id": "  "}, tmp_path, 5.0)
    assert result.ok is False
    assert result.error_code == "invalid_args"


def test_unknown_plan_is_not_found(tmp_path: Path) -> None:
    result = _tool(tmp_path).fn({"plan_id": "plan_missing"}, tmp_path, 5.0)
    assert result.ok is False
    assert result.error_code == "not_found"


def test_unapproved_plan_is_refused(tmp_path: Path) -> None:
    _env(tmp_path)
    meta = ingest_spec(tmp_path, content=json.dumps(OPENAPI), name="Demo API", env_id="demo")
    plan = fallback_design(tmp_path, spec_id=meta["spec_id"], intent="只读冒烟")
    save_plan(tmp_path, plan)  # draft
    result = _tool(tmp_path).fn({"plan_id": plan["plan_id"]}, tmp_path, 5.0)
    assert result.ok is False
    assert result.error_code == "plan_not_approved"


def test_write_plan_is_refused_until_plan_level_approval_exists(tmp_path: Path) -> None:
    _env(tmp_path)
    write_api = {
        "openapi": "3.0.0",
        "info": {"title": "Write", "version": "1"},
        "paths": {
            "/api/v1/items": {"post": {"operationId": "create_item", "responses": {"201": {"description": "created"}}}}
        },
    }
    meta = ingest_spec(tmp_path, content=json.dumps(write_api), name="Write API", env_id="demo")
    plan = normalize_plan(
        tmp_path,
        {
            "plan_id": "write_plan",
            "steps": [
                {
                    "id": "create_item",
                    "operation_id": "create_item",
                    "request": {"method": "POST", "path": "/api/v1/items"},
                    "assertions": [{"target": "status", "op": "eq", "expected": 201}],
                }
            ],
        },
        spec_id=meta["spec_id"],
    )
    plan["status"] = "approved"
    save_plan(tmp_path, plan)
    result = _tool(tmp_path).fn({"plan_id": "write_plan"}, tmp_path, 5.0)
    assert result.ok is False
    assert result.error_code == "write_plan_unsupported"


def test_runs_readonly_plan_and_returns_structured_report(tmp_path: Path) -> None:
    _env(tmp_path)
    plan_id = _approved_readonly_plan(tmp_path)

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path in {"/healthz", "/api/v1/products"}
        return httpx.Response(200, json={"items": []})

    result = _tool(tmp_path, httpx.MockTransport(handler)).fn({"plan_id": plan_id}, tmp_path, 30.0)
    assert result.ok is True
    data = result.data
    assert data["plan_id"] == plan_id
    assert data["status_verdict"] == "passed"
    assert data["summary"].startswith("2/2")
    assert data["test_run_id"].startswith("tr_")
    assert len(data["report"]["results"]) == 2
    assert data["report"]["results"][0]["status_verdict"] == "passed"


def test_failed_assertion_is_reported_not_raised(tmp_path: Path) -> None:
    _env(tmp_path)
    plan_id = _approved_readonly_plan(tmp_path)

    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(500, json={"error": "boom"})

    result = _tool(tmp_path, httpx.MockTransport(handler)).fn({"plan_id": plan_id}, tmp_path, 30.0)
    # 断言失败不是工具失败：工具跑完了，结论是 failed。
    assert result.ok is True
    assert result.data["status_verdict"] == "failed"
    assert result.data["summary"].startswith("0/2")


def test_registered_in_app_registry(tmp_path: Path) -> None:
    _env(tmp_path)
    app_obj = build_app(tmp_path, options=BuildOptions(include_test_tool=True))
    assert TEST_TOOL_NAME in app_obj.registry.names()


def test_not_registered_by_default(tmp_path: Path) -> None:
    """默认装配不改变工具目录：装工具是显式选择，不是副作用。"""
    _env(tmp_path)
    app_obj = build_app(tmp_path)
    assert TEST_TOOL_NAME not in app_obj.registry.names()
