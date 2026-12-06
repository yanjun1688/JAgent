"""GET /api/verdicts：结论出口的契约测试。

只测形状与失败诚实性：空数据、旧 TestRun 投影、环境过滤、未知 run 404、损坏账本 409。
"""

from __future__ import annotations

import json
from pathlib import Path

from starlette.testclient import TestClient

from jagent.api import create_app


def _write_test_run(root: Path, payload: dict | None = None) -> None:
    directory = root / "testplatform" / "test-runs"
    directory.mkdir(parents=True, exist_ok=True)
    body = payload or {
        "test_run_id": "tr_abc123",
        "plan_id": "plan_1",
        "plan_version": 1,
        "env_id": "demo",
        "status": "passed",
        "started_at": "2026-12-06T03:00:00Z",
        "finished_at": "2026-12-06T03:00:05Z",
        "duration_ms": 5000,
        "results": [
            {
                "step_id": "probe",
                "method": "GET",
                "path": "/orders",
                "status": 200,
                "elapsed_ms": 12,
                "error": "",
                "assertions": [
                    {
                        "target": "status",
                        "op": "eq",
                        "expected": 200,
                        "actual": 200,
                        "status": "passed",
                        "reason": "",
                    }
                ],
                "status_verdict": "passed",
            }
        ],
    }
    (directory / f"{body['test_run_id']}.json").write_text(json.dumps(body), encoding="utf-8")


def test_empty_workspace_returns_undecidable_not_pass(tmp_path: Path) -> None:
    client = TestClient(create_app(root=tmp_path))
    response = client.get("/api/verdicts")
    assert response.status_code == 200
    body = response.json()
    assert body["items"] == []
    assert body["rollup"]["outcome"] == "undecidable"
    assert body["rollup"]["reason"] == "没有声明任何期望"
    assert body["schema_version"] == 1


def test_legacy_test_run_is_projected(tmp_path: Path) -> None:
    _write_test_run(tmp_path)
    client = TestClient(create_app(root=tmp_path))
    body = client.get("/api/verdicts").json()
    (item,) = body["items"]
    assert item["outcome"] == "pass"
    assert item["basis"] == "assertion"
    assert item["source"]["legacy"] is True
    assert body["rollup"]["outcome"] == "pass"


def test_env_filter(tmp_path: Path) -> None:
    _write_test_run(tmp_path)
    client = TestClient(create_app(root=tmp_path))
    assert client.get("/api/verdicts?env_id=demo").json()["rollup"]["total"] == 1
    assert client.get("/api/verdicts?env_id=other").json()["rollup"]["total"] == 0


def test_unknown_run_is_404(tmp_path: Path) -> None:
    client = TestClient(create_app(root=tmp_path))
    response = client.get("/api/verdicts?run_id=run_missing")
    assert response.status_code == 404
    assert response.json()["status"] == "error"


def test_corrupt_verdict_ledger_is_409(tmp_path: Path) -> None:
    directory = tmp_path / "standards"
    directory.mkdir()
    (directory / "_verdicts.json").write_text("{not json", encoding="utf-8")
    client = TestClient(create_app(root=tmp_path))
    response = client.get("/api/verdicts")
    assert response.status_code == 409
    assert "签发账本已损坏" in response.json()["message"]
