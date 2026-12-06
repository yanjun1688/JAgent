"""从接口文档生成候选标准：用户只确认，不写断言。"""

from __future__ import annotations

import json
from pathlib import Path

from starlette.testclient import TestClient

from jagent.api import create_app
from jagent.testplatform.standard_candidates import candidates
from jagent.testplatform.specs import ingest_spec

OPENAPI = {
    "openapi": "3.0.0",
    "info": {"title": "Demo", "version": "1"},
    "paths": {
        "/api/v1/products": {
            "get": {
                "operationId": "list_products",
                "summary": "商品列表",
                "responses": {
                    "200": {
                        "description": "ok",
                        "content": {
                            "application/json": {
                                "schema": {
                                    "type": "object",
                                    "required": ["id", "name"],
                                    "properties": {"id": {"type": "string"}, "name": {"type": "string"}},
                                }
                            }
                        },
                    }
                },
            }
        },
        "/api/v1/orders": {
            "post": {
                "operationId": "create_order",
                "summary": "创建订单",
                "responses": {"201": {"description": "created"}},
            }
        },
    },
}


def _ingest(root: Path) -> dict:
    return ingest_spec(root, content=json.dumps(OPENAPI), name="Demo", env_id="demo")


def test_candidates_are_plain_sentences_bound_to_interfaces(tmp_path: Path) -> None:
    meta = _ingest(tmp_path)

    rows = candidates(tmp_path, meta["spec_id"])

    by_business = {row["business"]: row for row in rows}
    assert "GET /api/v1/products 返回 200" in by_business
    assert "GET /api/v1/products 的返回体包含 id" in by_business
    status = by_business["GET /api/v1/products 返回 200"]
    assert status["assertion"]["operation"] == "GET /api/v1/products"
    assert status["assertion"]["expected"] == 200
    assert status["write"] is False


def test_write_operations_are_flagged(tmp_path: Path) -> None:
    meta = _ingest(tmp_path)

    rows = candidates(tmp_path, meta["spec_id"])

    create = next(row for row in rows if row["operation"] == "POST /api/v1/orders")
    assert create["write"] is True
    assert create["assertion"]["expected"] == 201


def test_candidate_ids_are_valid_and_unique(tmp_path: Path) -> None:
    meta = _ingest(tmp_path)

    ids = [row["standard_id"] for row in candidates(tmp_path, meta["spec_id"])]

    assert len(ids) == len(set(ids))
    assert all(len(item) <= 64 and item[0].isalpha() for item in ids)


def test_api_lists_candidates_for_a_spec(tmp_path: Path) -> None:
    client = TestClient(create_app(root=tmp_path))
    created = client.post(
        "/api/specs",
        json={"content": json.dumps(OPENAPI), "name": "Demo", "env_id": "demo"},
    )
    spec_id = created.json()["spec"]["spec_id"]

    response = client.get(f"/api/specs/{spec_id}/standard-candidates")

    assert response.status_code == 200
    assert response.json()["candidates"]


def test_bulk_create_skips_duplicates_and_keeps_operations(tmp_path: Path) -> None:
    client = TestClient(create_app(root=tmp_path))
    spec_id = client.post(
        "/api/specs",
        json={"content": json.dumps(OPENAPI), "name": "Demo", "env_id": "demo"},
    ).json()["spec"]["spec_id"]
    rows = client.get(f"/api/specs/{spec_id}/standard-candidates").json()["candidates"][:2]

    first = client.post("/api/standards/bulk", json={"spec_id": spec_id, "candidates": rows})
    second = client.post("/api/standards/bulk", json={"spec_id": spec_id, "candidates": rows})

    assert first.status_code == 200
    assert len(first.json()["created"]) == 2
    assert second.json()["created"] == []
    assert len(second.json()["skipped"]) == 2
    listed = client.get("/api/standards").json()["standards"]
    assert {row["standard_id"] for row in listed} == set(first.json()["created"])
    assert all(row["assertion"]["operation"] for row in listed)
    assert all(row["version"] == 1 for row in listed)


def test_bulk_unknown_spec_is_404(tmp_path: Path) -> None:
    client = TestClient(create_app(root=tmp_path))

    response = client.post("/api/standards/bulk", json={"spec_id": "spec_missing", "candidates": []})

    assert response.status_code == 404
