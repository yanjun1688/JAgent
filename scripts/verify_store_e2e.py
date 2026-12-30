"""JAgent 端到端真实验收脚本：覆盖 JAgent_store 部署、26 接口自动化测试与 AIOps 故障闭环。"""

from __future__ import annotations

import shutil
import subprocess
import tempfile
import time
import uuid
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from jagent.pes.ports import NoModel
from jagent.pes.wiring import build_pes, create_app

STORE_DIR = Path(r"D:\Project\JAgent_store")
STORE_BASE = "http://127.0.0.1:8100"


def _must(resp: Any, expected: int = 200) -> dict[str, Any]:
    if resp.status_code != expected:
        raise AssertionError(f"HTTP {resp.status_code} != {expected}: {resp.text}")
    return dict(resp.json())


def _build_store_flow_cases(tag: str) -> list[dict[str, Any]]:
    email = f"qa+{tag}@example.com"
    pwd = "QaPass123!"
    cust_hdr = {"Authorization": "Bearer {{customer_token}}"}
    admin_hdr = {"Authorization": "Bearer {{admin_token}}"}
    return [
        {
            "id": "c_cats",
            "name": "公开分类列表",
            "method": "GET",
            "path": "/api/v1/categories",
            "extract": {"category_id": "$.results.0.id"},
            "assertions": [
                {"type": "status_equals", "expected": 200},
                {"type": "json_path_gte", "path": "$.count", "expected": 3},
            ],
        },
        {
            "id": "c_unauth",
            "name": "未认证访问购物车返回 401",
            "method": "GET",
            "path": "/api/v1/cart",
            "requires_auth": True,
            "skip_auth": True,
            "assertions": [
                {"type": "status_equals", "expected": 401},
                {"type": "json_path_equals", "path": "$.error.code", "expected": "not_authenticated"},
            ],
        },
        {
            "id": "c_reg",
            "name": "顾客注册",
            "method": "POST",
            "path": "/api/v1/auth/register",
            "body": {"email": email, "password": pwd, "name": f"QA {tag}"},
            "assertions": [{"type": "status_equals", "expected": 201}],
        },
        {
            "id": "c_cust_login",
            "name": "顾客登录",
            "method": "POST",
            "path": "/api/v1/auth/login",
            "depends_on": ["c_reg"],
            "body": {"email": email, "password": pwd},
            "extract": {"customer_token": "$.access"},
            "assertions": [{"type": "status_equals", "expected": 200}],
        },
        {
            "id": "c_admin_login",
            "name": "管理员登录",
            "method": "POST",
            "path": "/api/v1/auth/login",
            "body": {"email": "admin@example.com", "password": "Admin123!"},
            "extract": {"admin_token": "$.access"},
            "assertions": [{"type": "status_equals", "expected": 200}],
        },
        {
            "id": "c_cust_forbidden",
            "name": "普通顾客访问管理员接口返回 403",
            "method": "GET",
            "path": "/api/v1/admin/orders",
            "requires_auth": True,
            "depends_on": ["c_cust_login"],
            "headers": cust_hdr,
            "assertions": [
                {"type": "status_equals", "expected": 403},
                {"type": "json_path_equals", "path": "$.error.code", "expected": "permission_denied"},
            ],
        },
        {
            "id": "c_admin_prod",
            "name": "管理员创建唯一商品",
            "method": "POST",
            "path": "/api/v1/admin/products",
            "requires_auth": True,
            "depends_on": ["c_cats", "c_admin_login"],
            "headers": admin_hdr,
            "body": {
                "category_id": "{{category_id}}",
                "name": f"QA Item {tag}",
                "slug": f"qa-{tag}",
                "description": "E2E automated item",
                "price_cents": 2500,
                "stock": 10,
                "active": True,
            },
            "extract": {"product_id": "$.id"},
            "assertions": [{"type": "status_equals", "expected": 201}],
        },
        {
            "id": "c_addr",
            "name": "顾客创建收货地址",
            "method": "POST",
            "path": "/api/v1/addresses",
            "requires_auth": True,
            "depends_on": ["c_cust_login"],
            "headers": cust_hdr,
            "body": {
                "recipient": "QA User",
                "phone": "13800000000",
                "line1": "1 Demo Road",
                "line2": "",
                "city": "Shanghai",
                "province": "Shanghai",
                "postal_code": "200000",
                "is_default": True,
            },
            "extract": {"address_id": "$.id"},
            "assertions": [{"type": "status_equals", "expected": 201}],
        },
        {
            "id": "c_cart1",
            "name": "顾客加购 2 件商品",
            "method": "POST",
            "path": "/api/v1/cart/items",
            "requires_auth": True,
            "depends_on": ["c_admin_prod", "c_cust_login"],
            "headers": cust_hdr,
            "body": {"product_id": "{{product_id}}", "quantity": 2},
            "assertions": [{"type": "status_equals", "expected": 200}],
        },
        {
            "id": "c_order1",
            "name": "顾客幂等下单（满 5000 免运费）",
            "method": "POST",
            "path": "/api/v1/orders",
            "requires_auth": True,
            "depends_on": ["c_cart1", "c_addr"],
            "headers": {**cust_hdr, "Idempotency-Key": f"idem-ord-{tag}"},
            "body": {"address_id": "{{address_id}}"},
            "extract": {"order_id": "$.id"},
            "assertions": [
                {"type": "status_equals", "expected": 201},
                {"type": "json_path_equals", "path": "$.total_cents", "expected": 5000},
                {"type": "json_path_equals", "path": "$.shipping_cents", "expected": 0},
                {"type": "json_path_equals", "path": "$.status", "expected": "pending"},
            ],
        },
        {
            "id": "c_order1_retry",
            "name": "重复 Idempotency-Key 返回原订单",
            "method": "POST",
            "path": "/api/v1/orders",
            "requires_auth": True,
            "depends_on": ["c_order1"],
            "headers": {**cust_hdr, "Idempotency-Key": f"idem-ord-{tag}"},
            "body": {"address_id": "{{address_id}}"},
            "assertions": [
                {"type": "status_in", "expected": [200, 201]},
                {"type": "json_path_equals", "path": "$.id", "expected": "{{order_id}}"},
            ],
        },
        {
            "id": "c_pay1",
            "name": "顾客幂等支付",
            "method": "POST",
            "path": "/api/v1/orders/{{order_id}}/pay",
            "requires_auth": True,
            "depends_on": ["c_order1_retry"],
            "headers": {**cust_hdr, "Idempotency-Key": f"idem-pay-{tag}"},
            "body": {"method": "mock_card"},
            "assertions": [
                {"type": "status_equals", "expected": 200},
                {"type": "json_path_equals", "path": "$.status", "expected": "paid"},
            ],
        },
        {
            "id": "c_ship1",
            "name": "管理员发货",
            "method": "POST",
            "path": "/api/v1/admin/orders/{{order_id}}/ship",
            "requires_auth": True,
            "depends_on": ["c_pay1", "c_admin_login"],
            "headers": admin_hdr,
            "body": {"carrier": "SF", "tracking_number": f"SF{tag}"},
            "assertions": [
                {"type": "status_equals", "expected": 200},
                {"type": "json_path_equals", "path": "$.status", "expected": "shipped"},
            ],
        },
        {
            "id": "c_confirm1",
            "name": "顾客确认收货",
            "method": "POST",
            "path": "/api/v1/orders/{{order_id}}/confirm",
            "requires_auth": True,
            "depends_on": ["c_ship1"],
            "headers": cust_hdr,
            "assertions": [
                {"type": "status_equals", "expected": 200},
                {"type": "json_path_equals", "path": "$.status", "expected": "completed"},
            ],
        },
        {
            "id": "c_cart2",
            "name": "取消链路：加购 2 件",
            "method": "POST",
            "path": "/api/v1/cart/items",
            "requires_auth": True,
            "depends_on": ["c_confirm1"],
            "headers": cust_hdr,
            "body": {"product_id": "{{product_id}}", "quantity": 2},
            "assertions": [{"type": "status_equals", "expected": 200}],
        },
        {
            "id": "c_order2",
            "name": "取消链路：下单",
            "method": "POST",
            "path": "/api/v1/orders",
            "requires_auth": True,
            "depends_on": ["c_cart2"],
            "headers": cust_hdr,
            "body": {"address_id": "{{address_id}}"},
            "extract": {"cancel_order_id": "$.id"},
            "assertions": [{"type": "status_equals", "expected": 201}],
        },
        {
            "id": "c_cancel2",
            "name": "取消链路：取消订单并恢复库存",
            "method": "POST",
            "path": "/api/v1/orders/{{cancel_order_id}}/cancel",
            "requires_auth": True,
            "depends_on": ["c_order2"],
            "headers": cust_hdr,
            "assertions": [
                {"type": "status_equals", "expected": 200},
                {"type": "json_path_equals", "path": "$.status", "expected": "cancelled"},
            ],
        },
        {
            "id": "c_stock_after_cancel",
            "name": "验证取消后库存恢复为 8",
            "method": "GET",
            "path": "/api/v1/products/{{product_id}}",
            "depends_on": ["c_cancel2"],
            "assertions": [
                {"type": "status_equals", "expected": 200},
                {"type": "json_path_equals", "path": "$.stock", "expected": 8},
            ],
        },
        {
            "id": "c_cart3",
            "name": "退款链路：加购 3 件",
            "method": "POST",
            "path": "/api/v1/cart/items",
            "requires_auth": True,
            "depends_on": ["c_stock_after_cancel"],
            "headers": cust_hdr,
            "body": {"product_id": "{{product_id}}", "quantity": 3},
            "assertions": [{"type": "status_equals", "expected": 200}],
        },
        {
            "id": "c_order3",
            "name": "退款链路：下单",
            "method": "POST",
            "path": "/api/v1/orders",
            "requires_auth": True,
            "depends_on": ["c_cart3"],
            "headers": cust_hdr,
            "body": {"address_id": "{{address_id}}"},
            "extract": {"refund_order_id": "$.id"},
            "assertions": [{"type": "status_equals", "expected": 201}],
        },
        {
            "id": "c_pay3",
            "name": "退款链路：支付",
            "method": "POST",
            "path": "/api/v1/orders/{{refund_order_id}}/pay",
            "requires_auth": True,
            "depends_on": ["c_order3"],
            "headers": cust_hdr,
            "body": {"method": "mock_card"},
            "assertions": [{"type": "status_equals", "expected": 200}],
        },
        {
            "id": "c_refund3",
            "name": "退款链路：退款并恢复库存",
            "method": "POST",
            "path": "/api/v1/orders/{{refund_order_id}}/refund",
            "requires_auth": True,
            "depends_on": ["c_pay3"],
            "headers": cust_hdr,
            "assertions": [
                {"type": "status_equals", "expected": 200},
                {"type": "json_path_equals", "path": "$.status", "expected": "refunded"},
            ],
        },
        {
            "id": "c_stock_after_refund",
            "name": "验证退款后库存恢复为 8",
            "method": "GET",
            "path": "/api/v1/products/{{product_id}}",
            "depends_on": ["c_refund3"],
            "assertions": [
                {"type": "status_equals", "expected": 200},
                {"type": "json_path_equals", "path": "$.stock", "expected": 8},
            ],
        },
        {
            "id": "c_overstock",
            "name": "负向测试：加购超库存返回 400/409",
            "method": "POST",
            "path": "/api/v1/cart/items",
            "requires_auth": True,
            "depends_on": ["c_stock_after_refund"],
            "headers": cust_hdr,
            "body": {"product_id": "{{product_id}}", "quantity": 99},
            "assertions": [{"type": "status_in", "expected": [400, 409]}],
        },
    ]


def _detect_runtime_mode() -> str:
    try:
        proc = subprocess.run(["docker", "info"], capture_output=True, timeout=5, check=False)  # noqa: S603,S607
        if proc.returncode == 0:
            return "docker"
    except (OSError, subprocess.TimeoutExpired):
        pass
    return "local_process"


def run_e2e() -> None:
    tmp_root = Path(tempfile.mkdtemp(prefix="jagent_e2e_"))
    mode = _detect_runtime_mode()
    print(f"[Init] Selected Ops runtime_mode={mode}")
    client: TestClient | None = None
    service_id = ""
    try:
        app = build_pes(tmp_root, model=NoModel(), with_mcp=False)
        client = TestClient(create_app(app))

        # ── 阶段 A: Ops 部署与探活 ───────────────────────────────────────────
        svc = _must(
            client.post(
                "/api/ops/services",
                json={
                    "name": "store",
                    "workspace_path": str(STORE_DIR),
                    "compose_file": "docker-compose.yml",
                    "base_url": STORE_BASE,
                    "health_url": f"{STORE_BASE}/healthz",
                    "openapi_url": f"{STORE_BASE}/api/schema/",
                    "runtime_mode": mode,
                    "port": 8100,
                },
            )
        )
        service_id = svc["service_id"]
        deploy = _must(
            client.post(
                "/api/ops/executions",
                json={"service_id": service_id, "runbook_id": "deploy_compose", "params": {"build": True}},
            )
        )
        assert deploy["status"] == "pending_approval"
        approved = _must(client.post(f"/api/ops/executions/{deploy['exec_id']}/decision", json={"decision": "approve"}))
        assert approved["status"] == "succeeded", f"deploy failed: {approved}"

        healthy = False
        for _ in range(15):
            hc = _must(
                client.post("/api/ops/executions", json={"service_id": service_id, "runbook_id": "health_check"})
            )
            if hc["status"] == "succeeded":
                healthy = True
                break
            time.sleep(2)
        assert healthy, "store /healthz did not become healthy in time"
        ins = _must(client.post(f"/api/ops/services/{service_id}/inspect"))
        assert ins["healthy"] is True
        print("[Stage A] Store deployed & healthy (200 OK)")

        # ── 阶段 B: API Studio 26 接口导入 + 全链路自动化测试 ──────────────
        proj = _must(
            client.post(
                "/api/studio/projects",
                json={"name": "store-e2e", "base_url": STORE_BASE, "service_id": service_id},
            )
        )
        project_id = proj["id"]
        _must(
            client.put(
                f"/api/ops/services/{service_id}",
                json={
                    "name": "store",
                    "workspace_path": str(STORE_DIR),
                    "compose_file": "docker-compose.yml",
                    "base_url": STORE_BASE,
                    "health_url": f"{STORE_BASE}/healthz",
                    "openapi_url": f"{STORE_BASE}/api/schema/",
                    "api_project_id": project_id,
                    "runtime_mode": mode,
                    "port": 8100,
                },
            )
        )
        imp = _must(
            client.post(
                f"/api/studio/projects/{project_id}/import-spec",
                json={"mode": "url", "url": f"{STORE_BASE}/api/schema/"},
            )
        )
        assert len(imp["operations"]) == 26, f"expected 26 ops, got {len(imp['operations'])}"
        comp = _must(client.post(f"/api/studio/projects/{project_id}/compliance"))
        print(f"[Stage B] Imported 26 operations, compliance score={comp.get('score')}")

        cases = _build_store_flow_cases(uuid.uuid4().hex[:6])
        _must(client.put(f"/api/studio/projects/{project_id}/cases", json={"cases": cases}))
        run_doc = _must(
            client.post(
                f"/api/studio/projects/{project_id}/runs",
                json={"base_url": STORE_BASE, "require_write_approval": True},
            )
        )
        approvals = 0
        while run_doc["status"] == "waiting_human":
            run_doc = _must(client.post(f"/api/studio/runs/{run_doc['run_id']}/decision", json={"decision": "approve"}))
            approvals += 1

        steps = run_doc["steps"]
        failed = [s for s in steps if s["status"] != "passed"]
        assert run_doc["status"] == "completed" and not failed, f"API test failures: {failed}"
        report_resp = client.get(f"/api/studio/runs/{run_doc['run_id']}/report")
        assert report_resp.status_code == 200
        print(f"[Stage B] API Flow 100% PASS ({len(steps)}/{len(steps)} steps, {approvals} write approvals)")

        # ── 阶段 C: AIOps 契约漂移与故障调查闭环 ───────────────────────────
        drift = _must(client.post(f"/api/ops/services/{service_id}/drift"))
        assert drift["has_drift"] is False and drift["live_count"] == 26
        sigs = _must(client.get(f"/api/ops/services/{service_id}/signals"))["signals"]
        assert any(s["source"] == "api_test" for s in sigs)

        inc = _must(
            client.post(
                "/api/ops/incidents",
                json={"service_id": service_id, "title": "Store E2E 故障演练", "severity": "warn"},
            )
        )
        inv = _must(client.post(f"/api/ops/incidents/{inc['incident_id']}/investigate"))
        assert len(inv["evidence_timeline"]) >= 4 and len(inv["root_causes"]) >= 1
        rem = _must(client.post(f"/api/ops/incidents/{inc['incident_id']}/remediate"))
        rem_exec = _must(client.get(f"/api/ops/executions/{rem['remediation_exec_id']}"))
        if rem_exec["status"] == "pending_approval":
            _must(client.post(f"/api/ops/executions/{rem_exec['exec_id']}/decision", json={"decision": "approve"}))
        res = _must(client.post(f"/api/ops/incidents/{inc['incident_id']}/resolve"))
        assert res["status"] == "resolved"
        ov = _must(client.get("/api/ops/overview"))
        assert ov["services_total"] == 1 and ov["active_incidents_count"] == 0
        print("[Stage C] Drift=0, Incident investigated, remediated & resolved")
    finally:
        if client is not None and service_id:
            try:
                stop_ex = client.post(
                    "/api/ops/executions",
                    json={"service_id": service_id, "runbook_id": "stop_service"},
                ).json()
                if stop_ex.get("status") == "pending_approval":
                    client.post(f"/api/ops/executions/{stop_ex['exec_id']}/decision", json={"decision": "approve"})
            except Exception:
                pass
        shutil.rmtree(tmp_root, ignore_errors=True)


if __name__ == "__main__":
    run_e2e()
