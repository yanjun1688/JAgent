"""M5 标准 API：CRUD + run 求值 + 重跑差异 + 签发留痕（W3）。

求值端点用真实旅程 run（DraftPlanner + MockTransport，W1 E2E 同款机械）——
标准命中是评估投影对真实事件流的求值，不是 mock 出来的形状。
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest
from starlette.testclient import TestClient

from jagent.api import create_app
from jagent.contracts import IntentType, Plan, RunStatus, Step, Verify
from jagent.environments import AuthSpec, EnvRecord, save_environment, set_active
from jagent.wiring import BuildOptions, build_app
from tests.support import DraftPlanner, FixedRouter

TOKEN = "tok-123-secret"
PHONE = "13812345678"
ORDER = "ORD-1001"


def _demo_handler(request: httpx.Request) -> httpx.Response:
    if request.url.path == "/orders" and request.method == "GET":
        return httpx.Response(
            200, headers={"Set-Cookie": "session=demo-cookie-xyz"}, json={"orders": [], "phone": PHONE}
        )
    if request.url.path == "/orders" and request.method == "POST":
        return httpx.Response(201, json={"order_id": ORDER, "echo_body": request.content.decode("utf-8")})
    if request.url.path == f"/orders/{ORDER}":
        return httpx.Response(200, json={"order_id": ORDER, "status": "PAID"})
    return httpx.Response(404, json={"detail": "not found"})


class _ReporterModel:
    def complete(self, *, system: str = "", prompt: str = "", temperature: float = 0.0):
        from jagent.ports import ModelReply

        if "收尾总结者" in system:
            return ModelReply(text="主链路执行完成。")
        raise AssertionError(f"unexpected model call: {system[:40]}")


class _JourneyPlanner:
    draft_capable = True

    def plan(self, **kwargs: Any) -> Plan:
        contract = Verify(postcondition="observation_present", params={"name": "status"})
        return Plan(
            steps=(
                Step(id="probe", tool="http.read", args={"method": "GET", "path": "/orders"}, verify=contract),
                Step(
                    id="create",
                    tool="http.write",
                    args={"method": "POST", "path": "/orders", "body": json.dumps({"item": "A", "qty": 1})},
                    gated=True,
                ),
                Step(
                    id="confirm",
                    tool="http.read",
                    args={"method": "GET", "path": f"/orders/{ORDER}"},
                    verify=contract,
                ),
            ),
        )


@pytest.fixture()
def client(tmp_path: Path) -> Iterator[tuple[TestClient, Any, str]]:
    save_environment(
        tmp_path,
        EnvRecord(
            env_id="demo",
            name="演示环境",
            base_url="https://demo.example.com",
            auth=AuthSpec(type="bearer", value=TOKEN),
        ),
    )
    set_active(tmp_path, "demo")
    app_obj = build_app(
        tmp_path,
        options=BuildOptions(
            planner=DraftPlanner([_JourneyPlanner().plan()]),
            router=FixedRouter(IntentType.EXECUTE),
            model=_ReporterModel(),
            http_transport=httpx.MockTransport(_demo_handler),
        ),
    )
    try:
        api = create_app(root=tmp_path, app=app_obj)
        with TestClient(api) as test_client:
            # 走完一遍旅程，留下真实事件流供求值。
            first = app_obj.session.handle_turn("下个单看看主链路")
            assert first.status is RunStatus.WAITING_HUMAN
            app_obj.session_for_run(first.run_id).resume_run(first.run_id, "approve")
            yield test_client, app_obj, first.run_id
    finally:
        app_obj.close()


def _payload(standard_id: str = "order_paid", **overrides: object) -> dict[str, object]:
    payload: dict[str, object] = {
        "standard_id": standard_id,
        "env_id": "demo",
        "scene": "下单主链路",
        "business": "订单终态 = 已支付",
        "assertion": {
            "predicate": "field_eq",
            "step_id": "confirm",
            "field": "body_json.status",
            "expected": "PAID",
        },
        "source_run_id": "run_src",
        "note": "",
    }
    payload.update(overrides)
    return payload


def test_standards_crud_roundtrip(client: tuple[TestClient, Any, str]) -> None:
    """Given 标准 CRUD 全流程，When 建/改/删/列，Then 形状一致、软删保留。"""
    test_client, _, _ = client
    assert test_client.post("/api/standards", json=_payload()).status_code == 200
    assert test_client.post("/api/standards", json=_payload()).status_code == 409
    assert test_client.post("/api/standards", json=_payload("bad_scene", scene="")).status_code == 400

    updated = test_client.put("/api/standards/order_paid", json=_payload(business="订单必须已支付"))
    assert updated.status_code == 200

    listed = test_client.get("/api/standards").json()
    assert listed["standards"][0]["business"] == "订单必须已支付"
    assert listed["standards"][0]["status"] == "ok"

    assert test_client.delete("/api/standards/order_paid").status_code == 200
    listed = test_client.get("/api/standards").json()
    assert listed["standards"][0]["status"] == "deleted"


def test_run_evaluation_reports_hit(client: tuple[TestClient, Any, str]) -> None:
    """Given 旅程 run + 一条引用 confirm 步的标准，When 求值端点，
    Then 命中且 detail 带实际值——评估投影对真实事件流求值。"""
    test_client, _, run_id = client
    saved = test_client.post("/api/standards", json=_payload())
    assert saved.status_code == 200
    report = test_client.get(f"/api/runs/{run_id}/standards").json()
    assert report["run_id"] == run_id
    assert report["verdicts"][0]["standard_id"] == "order_paid"
    assert report["verdicts"][0]["verdict"] == "hit"
    assert "PAID" in report["verdicts"][0]["detail"]


def test_run_evaluation_undecidable_is_signable(client: tuple[TestClient, Any, str]) -> None:
    """Given 一条引用不存在步的标准（判不了），When 求值 + 签发，
    Then undecidable 可见且签发留痕落数据根文件（D-088 裁决）。"""
    test_client, app_obj, run_id = client
    test_client.post(
        "/api/standards",
        json=_payload(
            "ghost_step",
            scene="幽灵场景",
            business="不存在的步",
            assertion={"predicate": "status_eq", "step_id": "nope", "field": "", "expected": 200},
        ),
    )
    report = test_client.get(f"/api/runs/{run_id}/standards").json()
    verdicts = {item["standard_id"]: item for item in report["verdicts"]}
    assert verdicts["ghost_step"]["verdict"] == "undecidable"

    signed = test_client.post(
        "/api/standards/verdicts",
        json={"run_id": run_id, "entries": [{"standard_id": "ghost_step", "decision": "signed", "reason": "人工确认通过"}]},
    )
    assert signed.status_code == 200
    ledger = test_client.get("/api/standards/verdicts").json()
    assert ledger["verdicts"][-1]["entries"][0]["standard_id"] == "ghost_step"
    disk = (app_obj.root / "standards" / "_verdicts.json").read_text(encoding="utf-8")
    assert "人工确认通过" in disk


def test_compare_endpoint_lists_differences(client: tuple[TestClient, Any, str]) -> None:
    """Given 两次求值（同 run 冒充前后两次），When 对照端点，Then 机械三态可算。"""
    test_client, _, run_id = client
    test_client.post("/api/standards", json=_payload())
    diff = test_client.get(
        f"/api/standards/compare?current={run_id}&previous={run_id}"
    ).json()
    assert diff["passed"] == ["order_paid"]
    assert diff["new_failures"] == [] and diff["invalidated"] == []


def test_sign_verdict_rejects_unknown_decision(client: tuple[TestClient, Any, str]) -> None:
    """Given 签发决定值不在 signed/rejected，When 提交签发，Then 400 且账本不落盘。"""
    test_client, app_obj, run_id = client
    response = test_client.post(
        "/api/standards/verdicts",
        json={"run_id": run_id, "entries": [{"standard_id": "ghost_step", "decision": "maybe", "reason": ""}]},
    )
    assert response.status_code == 400
    assert not (app_obj.root / "standards" / "_verdicts.json").exists()


def test_sign_rejected_decision_is_recorded(client: tuple[TestClient, Any, str]) -> None:
    """Given 驳回决定，When 提交签发，Then 账本逐条保留 decision 与原因。"""
    test_client, app_obj, run_id = client
    response = test_client.post(
        "/api/standards/verdicts",
        json={"run_id": run_id, "entries": [{"standard_id": "ghost_step", "decision": "rejected", "reason": "证据不足"}]},
    )
    assert response.status_code == 200
    ledger = test_client.get("/api/standards/verdicts").json()["verdicts"]
    assert ledger[-1]["entries"][0]["decision"] == "rejected"
    assert ledger[-1]["entries"][0]["reason"] == "证据不足"
    assert "证据不足" in (app_obj.root / "standards" / "_verdicts.json").read_text(encoding="utf-8")


def test_corrupt_verdict_ledger_fails_closed(client: tuple[TestClient, Any, str]) -> None:
    """Given 账本文件损坏，When 签发/读取，Then 拒绝追加且不把历史当空账本。"""
    test_client, app_obj, run_id = client
    path = app_obj.root / "standards" / "_verdicts.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("{not json", encoding="utf-8")
    before = path.read_bytes()
    signed = test_client.post(
        "/api/standards/verdicts",
        json={"run_id": run_id, "entries": [{"standard_id": "ghost_step", "decision": "signed", "reason": ""}]},
    )
    assert signed.status_code == 400
    assert path.read_bytes() == before
    listed = test_client.get("/api/standards/verdicts")
    assert listed.status_code == 409


def test_empty_verdict_ledger_is_zero_state(client: tuple[TestClient, Any, str]) -> None:
    """Given 尚无账本文件，When 读取，Then 合法零态 []。"""
    test_client, _, _ = client
    assert test_client.get("/api/standards/verdicts").json() == {"verdicts": []}


def test_compare_rejects_unknown_run(client: tuple[TestClient, Any, str]) -> None:
    """Given 差异端点引用不存在的 run，When 对照，Then 404 而非空差异。"""
    test_client, _, run_id = client
    assert test_client.get(
        f"/api/standards/compare?current=missing_run&previous={run_id}"
    ).status_code == 404
    assert test_client.get("/api/standards/compare?current=&previous=").status_code == 404


def _second_run(app_obj: Any, steps: tuple[Step, ...]) -> str:
    """用另一份草稿再跑一次真实旅程（同一 transport，事件流独立）。"""
    app_obj.session.planner = DraftPlanner([Plan(steps=steps)])
    outcome = app_obj.session.handle_turn("再跑一遍")
    if outcome.status is RunStatus.WAITING_HUMAN:
        app_obj.session_for_run(outcome.run_id).resume_run(outcome.run_id, "approve")
    return outcome.run_id


def test_compare_lists_new_failures(client: tuple[TestClient, Any, str]) -> None:
    """Given 上次命中、这次状态码变了，When 对照，Then 新失败一栏非空。"""
    test_client, app_obj, run_id = client
    standard = _payload(
        "status_probe",
        assertion={"predicate": "status_eq", "step_id": "confirm", "field": "", "expected": 200},
    )
    assert test_client.post("/api/standards", json=standard).status_code == 200
    contract = Verify(postcondition="observation_present", params={"name": "status"})
    second = _second_run(
        app_obj,
        (
            Step(id="confirm", tool="http.read", args={"method": "GET", "path": "/orders/MISSING"}, verify=contract),
        ),
    )
    diff = test_client.get(
        f"/api/standards/compare?current={second}&previous={run_id}"
    ).json()
    assert diff["new_failures"] == ["status_probe"]
    assert diff["passed"] == [] and diff["invalidated"] == []


def test_compare_lists_invalidated(client: tuple[TestClient, Any, str]) -> None:
    """Given 上次命中、这次引用的步没跑，When 对照，Then 标准失效一栏非空。"""
    test_client, app_obj, run_id = client
    standard = _payload(
        "status_probe",
        assertion={"predicate": "status_eq", "step_id": "confirm", "field": "", "expected": 200},
    )
    assert test_client.post("/api/standards", json=standard).status_code == 200
    contract = Verify(postcondition="observation_present", params={"name": "status"})
    second = _second_run(
        app_obj,
        (
            Step(id="probe", tool="http.read", args={"method": "GET", "path": "/orders"}, verify=contract),
        ),
    )
    diff = test_client.get(
        f"/api/standards/compare?current={second}&previous={run_id}"
    ).json()
    assert diff["invalidated"] == ["status_probe"]


def test_sign_verdict_rejects_unknown_run(client: tuple[TestClient, Any, str]) -> None:
    """Given 签发请求引用不存在的 run，When 提交，Then 404 且账本不落盘。"""
    test_client, app_obj, _ = client
    response = test_client.post(
        "/api/standards/verdicts",
        json={"run_id": "ghost_run", "entries": [{"standard_id": "ghost_step", "decision": "signed", "reason": ""}]},
    )
    assert response.status_code == 404
    assert not (app_obj.root / "standards" / "_verdicts.json").exists()


def test_standard_can_bind_an_interface_and_bumps_version(client: tuple[TestClient, Any, str]) -> None:
    """Given 标准绑接口，When 新建再编辑，Then 版本 1→2，且不再依赖某次运行的 step_id。"""
    test_client, _, _ = client
    payload = _payload("op_bound")
    payload["assertion"] = {
        "predicate": "status_eq",
        "step_id": "",
        "operation": "GET /api/v1/products",
        "field": "",
        "expected": 200,
    }

    assert test_client.post("/api/standards", json=payload).status_code == 200
    rows = test_client.get("/api/standards").json()["standards"]
    row = next(item for item in rows if item["standard_id"] == "op_bound")
    assert row["assertion"]["operation"] == "GET /api/v1/products"
    assert row["version"] == 1

    assert test_client.put("/api/standards/op_bound", json=payload).status_code == 200
    rows = test_client.get("/api/standards").json()["standards"]
    row = next(item for item in rows if item["standard_id"] == "op_bound")
    assert row["version"] == 2
