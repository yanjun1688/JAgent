"""判定标准文档 API：文档 CRUD 与判定入口的边界。"""

from __future__ import annotations

from pathlib import Path

from starlette.testclient import TestClient

from jagent.api import create_app


def test_standard_docs_crud(tmp_path: Path) -> None:
    client = TestClient(create_app(root=tmp_path))

    saved = client.put("/api/standard-docs/orders", json={"content": "# 订单\n支付后必须是 PAID。\n"})
    assert saved.status_code == 200
    assert saved.json()["doc"]["title"] == "订单"

    listed = client.get("/api/standard-docs").json()["docs"]
    assert [row["name"] for row in listed] == ["orders"]

    fetched = client.get("/api/standard-docs/orders").json()["doc"]
    assert "必须是 PAID" in fetched["content"]

    assert client.delete("/api/standard-docs/orders").status_code == 200
    assert client.get("/api/standard-docs/orders").status_code == 404


def test_bad_doc_name_is_400(tmp_path: Path) -> None:
    client = TestClient(create_app(root=tmp_path))

    response = client.put("/api/standard-docs/Bad Name", json={"content": "x"})

    assert response.status_code == 400


def test_assess_unknown_run_is_404(tmp_path: Path) -> None:
    client = TestClient(create_app(root=tmp_path))

    assert client.post("/api/runs/run_missing/assess").status_code == 404
    assert client.get("/api/runs/run_missing/assessment").status_code == 404
