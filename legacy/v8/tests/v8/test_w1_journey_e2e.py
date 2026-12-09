"""W1 离线 E2E：一句话 → 探索 → 确认 → 执行 → 结论（旅程 A 主链路）。

场景（BDD，PRD §7.3 + 模块规格 M1/M2/M3 验收）：

Given 一个绑定好的测试环境（MockTransport 回显服务；响应故意带 Set-Cookie
与 PII 样本），用户说一句话。
When 一轮对话：planner 起草「只读探针 → 写操作（gated）→ 写后读回」三步。
Then：
1. run 在写操作处 waiting_human——写必确认（PRD 铁律 1），探针已先执行；
2. 批准对象可见（不是 hash，红队 RT-H3）；批准后 run 走完，turn 以结论收口；
3. **凭据与 PII 在事件流与产物库里零残留**——脱敏发生在工具边界、进真相之前
   （append-only 不可撤回）；业务值（订单号）原样保留（结论可复算，铁律 11）；
4. 每步验证等级 contract（status 是受信进程事实，D-062/D-069）；
5. run.started 带三键指纹环境（git_commit / config_hash）。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import httpx

from jagent.contracts import EventType, IntentType, Plan, RunStatus, Step, Verify
from jagent.environments import AuthSpec, EnvRecord, save_environment, set_active
from jagent.wiring import BuildOptions, build_app
from tests.support import FixedRouter

TOKEN = "tok-123-secret"
PHONE = "13812345678"
ORDER = "ORD-1001"

#: 回显服务：三个端点，响应故意带 Set-Cookie 与 PII（工具必须把它们脱在边界）。
def _demo_handler(request: httpx.Request) -> httpx.Response:
    if request.url.path == "/orders" and request.method == "GET":
        return httpx.Response(
            200,
            headers={"Set-Cookie": "session=demo-cookie-xyz"},
            json={"orders": [{"order_id": ORDER, "phone": PHONE, "status": "CREATED"}]},
        )
    if request.url.path == "/orders" and request.method == "POST":
        return httpx.Response(201, json={"order_id": ORDER, "echo_body": request.content.decode("utf-8")})
    if request.url.path == f"/orders/{ORDER}":
        return httpx.Response(200, json={"order_id": ORDER, "status": "PAID"})
    return httpx.Response(404, json={"detail": "not found"})


class _ReporterModel:
    """只应答收尾总结者的模型桩：journey 的解读层用一句话占位。"""

    def complete(self, *, system: str = "", prompt: str = "", temperature: float = 0.0):
        from jagent.ports import ModelReply

        if "收尾总结者" in system:
            return ModelReply(text="主链路执行完成，订单已支付。")
        raise AssertionError(f"unexpected model call: {system[:40]}")


def _journey_plan() -> Plan:
    contract_status = Verify(postcondition="observation_present", params={"name": "status"})
    return Plan(
        steps=(
            Step(id="probe", tool="http.read", args={"method": "GET", "path": "/orders"}, verify=contract_status),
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
                verify=contract_status,
            ),
        ),
    )


def _bind_demo_environment(root: Path) -> None:
    save_environment(
        root,
        EnvRecord(
            env_id="demo",
            name="演示环境",
            base_url="https://demo.example.com",
            auth=AuthSpec(type="bearer", value=TOKEN),
        ),
    )
    set_active(root, "demo")


def _all_event_payload_text(events: list[Any]) -> str:
    return "\n".join(json.dumps(event.payload, ensure_ascii=False, default=str) for event in events)


def test_one_sentence_to_conclusion_with_credential_and_pii_fence(tmp_path: Path) -> None:
    """Given 绑定环境 + MockTransport，When 一句话旅程走完，
    Then 铁律 1/10/11 全部在事件流上成立。"""
    _bind_demo_environment(tmp_path)
    app = build_app(
        tmp_path,
        options=BuildOptions(
            planner=_FixedPlan(),
            router=FixedRouter(IntentType.EXECUTE),
            model=_ReporterModel(),
            http_transport=httpx.MockTransport(_demo_handler),
        ),
    )
    try:
        # --- 探索 + 写确认：run 停在 gated 步 ---
        first = app.session.handle_turn("下个单看看主链路通不通")
        assert first.status is RunStatus.WAITING_HUMAN
        assert first.run_id is not None
        run = app.world.snapshot().runs[first.run_id]
        assert run.approval is not None
        approval_text = json.dumps(run.approval, ensure_ascii=False, default=str)
        assert "http.write" in approval_text and "create" in approval_text, "批准对象必须可见（RT-H3）"
        probe = next(
            event
            for event in app.store.read(run_id=first.run_id)
            if event.type is EventType.STEP_FINISHED and event.payload.get("step_id") == "probe"
        )
        assert probe.payload["status"] == "ok"
        assert probe.payload["observations"]["status"] == 200

        # --- 批准：写操作 + 写后读回走完，run completed，turn 以结论收口（形态 1）---
        second = app.session_for_run(first.run_id).resume_run(first.run_id, "approve")
        assert second.status == "answered", "turn 必成五收口：结论形态"
        delivery = second.delivery
        assert delivery is not None and "事实" in delivery.text
        assert delivery.interpretation == "主链路执行完成，订单已支付。"
        run = app.world.snapshot().runs[first.run_id]
        assert run.status is RunStatus.COMPLETED
        events = app.store.read(run_id=first.run_id)
        finished = [event.payload for event in events if event.type is EventType.STEP_FINISHED]
        assert [item["step_id"] for item in finished] == ["probe", "create", "confirm"]
        assert all(item["status"] == "ok" for item in finished)
        all_events = app.store.read()
        turn_ended = events_of_type(all_events, EventType.TURN_ENDED)[-1]
        assert turn_ended.payload["outcome"] == "answered"

        # --- 铁律 10：凭据/PII/响应 Cookie 在事件流与产物库零残留 ---
        payload_text = _all_event_payload_text(events)
        assert TOKEN not in payload_text, "注入凭据不得进事件流"
        assert PHONE not in payload_text, "PII 必须在工具边界脱敏"
        assert "demo-cookie-xyz" not in payload_text, "响应 Set-Cookie 不得进事件流"
        assert ORDER in payload_text, "业务值原样保留（铁律 11 可复算）"
        assert "<redacted>" in payload_text
        artifact_text = _all_artifact_text(app, events)
        assert TOKEN not in artifact_text and PHONE not in artifact_text and "demo-cookie-xyz" not in artifact_text
        assert "<redacted>" in artifact_text and ORDER in artifact_text

        # --- 铁律 I10/D-062：验证等级如实且可见 ---
        # 读步声明了合同后置条件 → contract；写步没有断言 → execution_only
        # （允许完成但必须可见——写操作的信任来自审批闸门，不来自假合同证据）。
        levels = {
            event.payload["step_id"]: event.payload["verification"]
            for event in events
            if event.type is EventType.STEP_VERIFIED
        }
        assert levels == {"probe": "contract", "create": "execution_only", "confirm": "contract"}

        # --- 指纹：run.started 带配置环境 ---
        started = next(event for event in events if event.type is EventType.RUN_STARTED)
        assert "config_hash" in started.payload["env"] and "git_commit" in started.payload["env"]
    finally:
        app.close()


def events_of_type(events: list[Any], event_type: EventType) -> list[Any]:
    return [event for event in events if event.type is event_type]


def _all_artifact_text(app: Any, events: list[Any]) -> str:
    """产物库全文（写入事件引用的每个 artifact），拼接后做泄漏扫描。"""
    texts: list[str] = []
    for event in events:
        if event.type is not EventType.ARTIFACT_WRITTEN:
            continue
        artifact_id = event.payload.get("artifact_id")
        if artifact_id:
            texts.append(app.artifacts.get_text(artifact_id))
    return "\n".join(texts)


class _FixedPlan:
    """单计划 planner 桩：每次 plan() 返回同一份旅程计划（tests.support.DraftPlanner
    的最小化变体，直接内联避免跨目录 import 夹具）。"""

    draft_capable = True

    def plan(self, **kwargs: Any) -> Plan:
        return _journey_plan()
