"""V8 测试平台：Spec/TestPlan/TestRun 的离线测试。"""

from __future__ import annotations

import json

import httpx
import pytest

from jagent.agent.model import ModelCallFailed
from jagent.environments import AuthSpec, EnvRecord, save_environment
from jagent.ports import ModelReply
from jagent.testplatform.designer import ModelQuotaExceededError, design_plan
from jagent.testplatform.explore import explore
from jagent.testplatform.llm_spec import parse_with_llm
from jagent.testplatform.repair import explain_run, suggest_repair
from jagent.testplatform.plans import (
    PlanError,
    fallback_design,
    get_plan,
    normalize_plan,
    save_plan,
)
from jagent.testplatform.runner import TestPlatformError, get_test_run, run_plan
from jagent.testplatform.specs import get_operations, ingest_spec

OPENAPI = {
    "openapi": "3.0.0",
    "info": {"title": "Demo", "version": "1.0.0"},
    "paths": {
        "/healthz": {
            "get": {
                "operationId": "health",
                "responses": {"200": {"description": "ok"}},
            }
        },
        "/api/v1/products": {
            "get": {
                "operationId": "list_products",
                "responses": {"200": {"description": "ok"}},
            }
        },
    },
}


def _env(root, env_id="demo"):
    save_environment(
        root,
        EnvRecord(
            env_id=env_id,
            name="Demo",
            base_url="http://demo.test",
            auth=AuthSpec(type="none", value=""),
        ),
    )


def _ingest(root, content=None, env_id="demo"):
    return ingest_spec(
        root,
        content=json.dumps(content or OPENAPI),
        name="Demo API",
        env_id=env_id,
        business_rules="商品列表必须返回 200。",
    )


def _read_plan(root, spec_id):
    return fallback_design(root, spec_id=spec_id, intent="只读冒烟")


def test_plan_accepts_path_parameter_placeholder(tmp_path):
    content = {
        "openapi": "3.0.0",
        "info": {"title": "Detail", "version": "1"},
        "paths": {
            "/api/v1/products/{id}": {
                "get": {
                    "operationId": "product_detail",
                    "responses": {"200": {"description": "ok"}},
                }
            }
        },
    }
    meta = _ingest(tmp_path, content)
    plan = normalize_plan(
        tmp_path,
        {
            "plan_id": "detail_plan",
            "steps": [
                {
                    "id": "product_detail",
                    "operation_id": "product_detail",
                    "request": {
                        "method": "GET",
                        "path": "/api/v1/products/abc",
                    },
                    "assertions": [{"target": "status", "op": "eq", "expected": 200}],
                }
            ],
        },
        spec_id=meta["spec_id"],
    )
    assert plan["steps"][0]["request"]["path"] == "/api/v1/products/abc"


def test_plan_rejects_undefined_variable(tmp_path):
    content = {
        "openapi": "3.0.0",
        "info": {"title": "Detail", "version": "1"},
        "paths": {
            "/api/v1/products/{id}": {
                "get": {
                    "operationId": "product_detail",
                    "responses": {"200": {"description": "ok"}},
                }
            }
        },
    }
    meta = _ingest(tmp_path, content)
    with pytest.raises(PlanError):
        normalize_plan(
            tmp_path,
            {
                "plan_id": "bad_var",
                "steps": [
                    {
                        "id": "product_detail",
                        "operation_id": "product_detail",
                        "request": {"method": "GET", "path": "/api/v1/products/${product_id}"},
                        "assertions": [{"target": "status", "op": "eq", "expected": 200}],
                    }
                ],
            },
            spec_id=meta["spec_id"],
        )


def test_extract_path_accepts_jsonpath_brackets(tmp_path):
    content = {
        "openapi": "3.0.0",
        "info": {"title": "List", "version": "1"},
        "paths": {
            "/api/v1/products": {
                "get": {
                    "operationId": "products",
                    "responses": {"200": {"description": "ok"}},
                }
            }
        },
    }
    meta = _ingest(tmp_path, content)
    plan = normalize_plan(
        tmp_path,
        {
            "plan_id": "extract_plan",
            "steps": [
                {
                    "id": "products",
                    "operation_id": "products",
                    "request": {"method": "GET", "path": "/api/v1/products"},
                    "extract": {"first_id": "results[0].id"},
                    "assertions": [{"target": "status", "op": "eq", "expected": 200}],
                }
            ],
        },
        spec_id=meta["spec_id"],
    )
    assert plan["steps"][0]["extract"]["first_id"] == "results.0.id"


def test_parse_swagger2_base_path(tmp_path):
    swagger = {
        "swagger": "2.0",
        "info": {"title": "Old", "version": "1"},
        "basePath": "/api/v1",
        "paths": {
            "/products": {
                "get": {
                    "operationId": "old_products",
                    "responses": {"200": {"description": "ok"}},
                }
            }
        },
    }
    meta = ingest_spec(tmp_path, content=json.dumps(swagger), name="Old", env_id="demo")
    operations = get_operations(tmp_path, meta["spec_id"])
    assert operations[0]["path"] == "/api/v1/products"


def test_parse_postman_collection(tmp_path):
    postman = {
        "info": {"name": "Demo", "schema": "https://schema.getpostman.com/json/collection/v2.1.0/collection.json"},
        "item": [
            {
                "name": "products",
                "request": {
                    "method": "GET",
                    "url": {"raw": "http://demo.test/api/v1/products"},
                },
            }
        ],
    }
    meta = ingest_spec(
        tmp_path,
        content=json.dumps(postman),
        name="Postman",
        env_id="demo",
        format="postman2",
    )
    operations = get_operations(tmp_path, meta["spec_id"])
    assert operations[0]["method"] == "GET"
    assert operations[0]["path"] == "/api/v1/products"


def test_parse_openapi_and_fallback_plan(tmp_path):
    meta = _ingest(tmp_path)
    operations = get_operations(tmp_path, meta["spec_id"])
    assert {op["operation_id"] for op in operations} == {"health", "list_products"}
    plan = _read_plan(tmp_path, meta["spec_id"])
    assert plan["spec_id"] == meta["spec_id"]
    assert all("assertions" in step for step in plan["steps"])
    saved = save_plan(tmp_path, plan)
    assert get_plan(tmp_path, saved["plan_id"])["status"] == "draft"


def test_plan_requires_operation_and_assertion(tmp_path):
    meta = _ingest(tmp_path)
    with pytest.raises(PlanError):
        normalize_plan(
            tmp_path,
            {
                "plan_id": "bad",
                "steps": [
                    {
                        "id": "x",
                        "operation_id": "missing",
                        "request": {"method": "GET", "path": "/x"},
                        "assertions": [{"target": "status", "op": "eq", "expected": 200}],
                    }
                ],
            },
            spec_id=meta["spec_id"],
        )
    with pytest.raises(PlanError):
        normalize_plan(
            tmp_path,
            {
                "plan_id": "bad2",
                "steps": [
                    {
                        "id": "health",
                        "operation_id": "health",
                        "request": {"method": "GET", "path": "/healthz"},
                        "assertions": [],
                    }
                ],
            },
            spec_id=meta["spec_id"],
        )


def test_run_readonly_plan_with_mock_transport(tmp_path):
    meta = _ingest(tmp_path)
    _env(tmp_path)
    plan = _read_plan(tmp_path, meta["spec_id"])
    plan["status"] = "approved"
    save_plan(tmp_path, plan)

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path in {"/healthz", "/api/v1/products"}
        return httpx.Response(200, json={"ok": True})

    result = run_plan(tmp_path, plan["plan_id"], transport=httpx.MockTransport(handler))
    assert result["status"] == "passed"
    assert len(result["results"]) == 2
    assert get_test_run(tmp_path, result["test_run_id"])["status"] == "passed"


def test_assertion_failure_is_test_failure(tmp_path):
    meta = _ingest(tmp_path)
    _env(tmp_path)
    plan = _read_plan(tmp_path, meta["spec_id"])
    plan["status"] = "approved"
    save_plan(tmp_path, plan)

    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(500, json={"error": "boom"})

    result = run_plan(tmp_path, plan["plan_id"], transport=httpx.MockTransport(handler))
    assert result["status"] == "failed"
    assert all(step["status_verdict"] == "failed" for step in result["results"])


def test_write_requires_explicit_approval(tmp_path):
    meta = _ingest(
        tmp_path,
        {
            "openapi": "3.0.0",
            "info": {"title": "Write", "version": "1"},
            "paths": {
                "/api/v1/items": {
                    "post": {
                        "operationId": "create_item",
                        "responses": {"201": {"description": "created"}},
                    }
                }
            },
        },
    )
    _env(tmp_path)
    plan = normalize_plan(
        tmp_path,
        {
            "plan_id": "write_plan",
            "name": "write",
            "steps": [
                {
                    "id": "create_item",
                    "operation_id": "create_item",
                    "request": {"method": "POST", "path": "/api/v1/items", "body": {"name": "x"}},
                    "assertions": [{"target": "status", "op": "eq", "expected": 201}],
                }
            ],
        },
        spec_id=meta["spec_id"],
    )
    plan["status"] = "approved"
    save_plan(tmp_path, plan)
    with pytest.raises(TestPlatformError) as exc:
        run_plan(tmp_path, plan["plan_id"], approve_writes=False)
    assert exc.value.code == "write_approval_required"


def test_extract_token_into_next_header(tmp_path):
    content = {
        "openapi": "3.0.0",
        "info": {"title": "Auth", "version": "1"},
        "paths": {
            "/api/v1/auth/login": {
                "post": {
                    "operationId": "login",
                    "responses": {"200": {"description": "ok"}},
                }
            },
            "/api/v1/users/me": {
                "get": {
                    "operationId": "me",
                    "responses": {"200": {"description": "ok"}},
                }
            },
        },
    }
    meta = _ingest(tmp_path, content)
    _env(tmp_path)
    plan = normalize_plan(
        tmp_path,
        {
            "plan_id": "auth_plan",
            "name": "auth",
            "steps": [
                {
                    "id": "login",
                    "operation_id": "login",
                    "request": {
                        "method": "POST",
                        "path": "/api/v1/auth/login",
                        "body": {"email": "a", "password": "b"},
                    },
                    "extract": {"token": "$.access"},
                    "assertions": [{"target": "status", "op": "eq", "expected": 200}],
                },
                {
                    "id": "me",
                    "operation_id": "me",
                    "request": {
                        "method": "GET",
                        "path": "/api/v1/users/me",
                        "headers": {"Authorization": "Bearer ${steps.login.token}"},
                    },
                    "depends_on": ["login"],
                    "assertions": [{"target": "status", "op": "eq", "expected": 200}],
                },
            ],
        },
        spec_id=meta["spec_id"],
    )
    plan["status"] = "approved"
    save_plan(tmp_path, plan)

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/login"):
            return httpx.Response(200, json={"access": "tok-123"})
        assert request.headers.get("Authorization") == "Bearer tok-123"
        return httpx.Response(200, json={"email": "a"})

    result = run_plan(tmp_path, plan["plan_id"], approve_writes=True, transport=httpx.MockTransport(handler))
    assert result["status"] == "passed"


def test_design_without_model_falls_back(tmp_path):
    meta = _ingest(tmp_path)
    result = design_plan(tmp_path, spec_id=meta["spec_id"], intent="只读", model=None)
    assert result["plan"]["provenance"]["origin"] == "template"
    assert result["warnings"]


def test_design_stops_on_quota(tmp_path):
    meta = _ingest(tmp_path)

    class QuotaModel:
        def complete(self, *, system: str, prompt: str, temperature: float = 0.0):
            raise ModelCallFailed("quota", status_code=429, body="insufficient quota")

    with pytest.raises(ModelQuotaExceededError):
        design_plan(tmp_path, spec_id=meta["spec_id"], intent="只读", model=QuotaModel())


def test_llm_parses_unstructured_document(tmp_path):
    class ParseModel:
        def complete(self, *, system: str, prompt: str, temperature: float = 0.0):
            return ModelReply(
                text=json.dumps(
                    {
                        "summary": {"title": "Legacy API", "version": "1"},
                        "operations": [
                            {
                                "operation_id": "health",
                                "method": "GET",
                                "path": "/healthz",
                                "summary": "health",
                                "responses": {"200": {"description": "ok"}},
                            }
                        ],
                    }
                )
            )

    meta = parse_with_llm(
        tmp_path,
        content="# Legacy API\nGET /healthz returns 200.",
        name="Legacy",
        env_id="demo",
        business_rules="health 必须 200",
        model=ParseModel(),
    )
    assert meta["format"] == "llm"
    assert meta["operation_count"] == 1
    assert get_operations(tmp_path, meta["spec_id"])[0]["path"] == "/healthz"


def _failed_run(tmp_path):
    meta = _ingest(tmp_path)
    _env(tmp_path)
    plan = _read_plan(tmp_path, meta["spec_id"])
    plan["status"] = "approved"
    save_plan(tmp_path, plan)

    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(500, json={"error": "boom"})

    run = run_plan(tmp_path, plan["plan_id"], transport=httpx.MockTransport(handler))
    return plan, run


def test_explain_and_repair_with_fake_model(tmp_path):
    plan, run = _failed_run(tmp_path)

    class RepairModel:
        def complete(self, *, system: str, prompt: str, temperature: float = 0.0):
            return ModelReply(
                text=json.dumps(
                    {
                        "classification": "api_bug",
                        "summary": "接口返回 500",
                        "findings": [{"evidence": "HTTP 500", "conclusion": "服务异常", "confidence": "high"}],
                        "plan": plan,
                    }
                )
            )

    explanation = explain_run(tmp_path, run["test_run_id"], RepairModel())
    assert explanation["analysis"]["classification"] == "api_bug"

    repaired = suggest_repair(tmp_path, run["test_run_id"], RepairModel())
    assert repaired["plan"]["provenance"]["origin"] == "ai_repair"
    assert repaired["plan"]["status"] == "draft"
    assert repaired["assertion_changes"] == []


def test_explore_returns_candidate_draft(tmp_path):
    meta = _ingest(tmp_path)

    class ExploreModel:
        def complete(self, *, system: str, prompt: str, temperature: float = 0.0):
            return ModelReply(
                text=json.dumps(
                    {
                        "findings": [
                            {"title": "列表可达性", "business": "商品列表", "risk": "medium", "evidence": "GET"}
                        ],
                        "plan": {
                            "steps": [
                                {
                                    "id": "products",
                                    "operation_id": "list_products",
                                    "request": {"method": "GET", "path": "/api/v1/products"},
                                    "assertions": [{"target": "status", "op": "eq", "expected": 200}],
                                }
                            ]
                        },
                    }
                )
            )

    result = explore(tmp_path, spec_id=meta["spec_id"], intent="探索商品列表", model=ExploreModel())
    assert result["findings"][0]["title"] == "列表可达性"
    assert result["plan"]["status"] == "draft"
    assert result["plan"]["provenance"]["origin"] == "ai_explore"


def test_explore_retries_after_invalid_candidate(tmp_path):
    meta = _ingest(tmp_path)
    calls = {"count": 0}

    class RetryModel:
        def complete(self, *, system: str, prompt: str, temperature: float = 0.0):
            calls["count"] += 1
            if calls["count"] == 1:
                plan = {
                    "steps": [
                        {
                            "id": "products",
                            "operation_id": "list_products",
                            "request": {
                                "method": "GET",
                                "path": "/api/v1/products",
                                "headers": {"X-Run": "${missing}"},
                            },
                            "assertions": [{"target": "status", "op": "eq", "expected": 200}],
                        }
                    ]
                }
            else:
                plan = {
                    "steps": [
                        {
                            "id": "products",
                            "operation_id": "list_products",
                            "request": {"method": "GET", "path": "/api/v1/products"},
                            "assertions": [{"target": "status", "op": "eq", "expected": 200}],
                        }
                    ]
                }
            return ModelReply(text=json.dumps({"findings": [], "plan": plan}))

    result = explore(tmp_path, spec_id=meta["spec_id"], intent="重试", model=RetryModel())
    assert calls["count"] == 2
    assert result["plan"] is not None
    assert result["warnings"]
