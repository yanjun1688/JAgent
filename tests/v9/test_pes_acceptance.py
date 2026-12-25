"""PES v2 两条验收链路（回归）。

A · 本地写删链路：fs.write 免审批 → fs.delete 走审批 → 挂起 → 批准恢复 → 条件写回
B · 同花顺 MCP 多工具：meta 查代码 → a_share 取快照（跨步 {{t1...}} 绑定）

两条都走**真实 HTTP 面**（FastAPI TestClient），只有模型被换成 `ScriptedModel`：
规划/收口是脚本化的，执行、审批、事件、写回全部是真代码、真沙箱、真 MCP。
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from jagent.pes.model import ModelCallFailed, ScriptedModel
from jagent.pes.wiring import build_pes, create_app

FILE_NAME = "demo.txt"

PLAN_A = {
    "kind": "plan",
    "rationale": "先写入再删除，验证不可逆操作必须人工审批",
    "tasks": [
        {
            "key": "t1",
            "capability": "fs_write",
            "args": {"path": FILE_NAME, "content": "PES-ACCEPT-A"},
            "depends_on": [],
            "note": "写入",
        },
        {
            "key": "t2",
            "capability": "fs_delete",
            "args": {"path": FILE_NAME},
            "depends_on": ["t1"],
            "note": "删除",
        },
    ],
}
SUMMARY_A = {
    "conclusion": "已写入并在人工批准后删除文件。",
    "reasons": [
        {"text": "写入步骤通过读回校验", "kind": "sourced", "ref": "step:t1"},
        {"text": "删除步骤在批准后通过路径缺失校验", "kind": "sourced", "ref": "step:t2"},
    ],
}

PLAN_B = {
    "kind": "plan",
    "rationale": "先按名称查代码，再按代码取快照",
    "tasks": [
        {
            "key": "t1",
            "capability": "meta_get_meta_tickers_search",
            "args": {"q": "贵州茅台", "limit": 3},
            "depends_on": [],
            "note": "查代码",
        },
        {
            "key": "t2",
            "capability": "a_share_get_a_share_prices_snapshot",
            "args": {"thscodes": "{{t1.data.0.thscode}}", "limit": 1},
            "depends_on": ["t1"],
            "note": "取快照",
        },
    ],
}
SUMMARY_B = {
    "conclusion": "600519.SH 最新快照读取完成。",
    "reasons": [
        {"text": "按名称检索到代码 600519.SH", "kind": "sourced", "ref": "step:t1"},
        {"text": "按代码取到最新交易日价格快照", "kind": "sourced", "ref": "step:t2"},
    ],
}


def _client(root: Path, plan: dict, summary: dict, *, with_mcp: bool) -> tuple[TestClient, object]:
    app = build_pes(root, model=ScriptedModel([plan, summary]), with_mcp=with_mcp)
    return TestClient(create_app(app)), app


def _events(client: TestClient, request_id: str) -> list[dict]:
    return client.get(f"/requests/{request_id}/events").json()["events"]


def test_acceptance_a_write_then_approved_delete(tmp_path: Path) -> None:
    client, app = _client(tmp_path, PLAN_A, SUMMARY_A, with_mcp=False)

    created = client.post("/requests", json={"text": "写入 demo.txt 然后删除", "session_id": "s_a"}).json()
    request_id = created["request_id"]

    # A1/A2/A3：两步计划 · 写到 fs.delete 才挂起
    assert created["status"] == "waiting_human", created
    steps = created["steps"]
    assert steps["t1"]["tool"] == "fs.write"
    assert steps["t2"]["tool"] == "fs.delete"
    assert steps["t1"]["status"] == "passed"
    assert [a["step_id"] for a in created["approvals"]] == ["t2"]

    # A4：挂起时文件还在（副作用没发生）
    target = tmp_path / "ws" / request_id / FILE_NAME
    assert target.is_file()

    # A5/A6：批准 → 恢复 → 真删掉
    approval_id = created["approval_id"]
    done = client.post(
        f"/requests/{request_id}/decision", json={"approval_id": approval_id, "decision": "approve"}
    ).json()
    assert done["status"] == "completed", done
    assert not target.exists()

    final = client.get(f"/requests/{request_id}").json()

    # A7：条件写回（计划含 reversible 副作用 → 必须写回）
    assert final["writebacks"], final
    events = _events(client, request_id)
    types = [e["type"] for e in events]
    assert types.index("writeback.committed") < types.index("run.completed")

    # A8：executing 阶段零模型调用（I5）
    assert final["models_by_stage"].get("executing", 0) == 0

    # A9：结论有源（I9）
    assert int(final["summary"]["sourced_count"]) >= 1

    # A10：计划事件 ≤ max_revisions + 1（I1）
    plan_events = types.count("plan.frozen") + types.count("plan.revised")
    assert plan_events <= 2

    # A11：三段式各一次且成对（I3）
    for stage in ("planning", "executing", "summarizing"):
        assert types.count("stage.started") >= 1
        started = [e for e in events if e["type"] == "stage.started" and e["payload"]["stage"] == stage]
        finished = [e for e in events if e["type"] == "stage.finished" and e["payload"]["stage"] == stage]
        assert len(started) == 1 and len(finished) == 1, (stage, len(started), len(finished))
    # A12：跨挂起的事实保真——摘要的事实源必须是事件流，不能只看恢复后的 outcome
    facts = app.pipeline._results_from_events(request_id)  # noqa: SLF001 - 锁定该缺陷的回归
    assert facts["t1"].ok is True and facts["t2"].ok is True, facts
    app.close()


def test_acceptance_b_ths_mcp_chain_with_binding(tmp_path: Path) -> None:
    client, app = _client(tmp_path, PLAN_B, SUMMARY_B, with_mcp=True)
    if not any(cap.name.startswith(("meta_", "a_share_")) for cap in app.catalog.all()):
        pytest.skip("同花顺 MCP 不可用（无网络或缺少 key）")

    created = client.post("/requests", json={"text": "用同花顺查 600519 最新交易日收盘价", "session_id": "s_b"}).json()
    request_id = created["request_id"]
    assert request_id.startswith("req_")
    if created["status"] == "failed":
        pytest.skip(f"MCP 执行失败，跳过在线用例：{created.get('failure_reason')}")

    # B1：命中真实 MCP 工具
    tools = {step["tool"] for step in created["steps"].values()}
    assert any(t.startswith("meta.") for t in tools), tools
    assert any(t.startswith("a_share.") for t in tools), tools
    assert created["status"] == "completed", created

    # B2：跨步绑定解析成功（t2 拿到 t1 的 thscode）
    obs = created["steps"]["t2"]["observations"]
    item = (obs.get("data") or {}).get("item", [{}])[0]
    assert item.get("thscode") == "600519.SH", item

    # B3：只读能力不触发审批
    assert created["approvals"] == []

    # B4：executing 阶段零模型调用（I5）
    assert created["models_by_stage"].get("executing", 0) == 0

    # B5：真实行情字段
    assert "last_price" in item or "price_change_ratio_pct" in item, sorted(item)

    # B6：纯读任务写回豁免，且不判失败（I6 条件化）
    assert created["writebacks"] == []

    # B7：结论有源且引用第二步（I9）
    seqs = created["summary"]["evidence_seqs"]
    assert any("t2" in str(x) for x in seqs), seqs
    app.close()


def test_model_quota_failure_degrades_not_500(tmp_path: Path) -> None:
    """模型故障（配额/网络）必须降级成可解释的失败，不能 500。"""

    class _QuotaModel:
        def complete(
            self,
            *,
            system: str = "",
            prompt: str = "",
            temperature: float = 0.0,
            thinking: str = "inherit",
        ):  # noqa: ANN201
            raise ModelCallFailed("model endpoint returned an error (HTTP 403): quota exhausted")

    app = build_pes(tmp_path, model=_QuotaModel(), with_mcp=False)
    client = TestClient(create_app(app))
    response = client.post("/requests", json={"text": "随便做点什么", "session_id": "s_q"})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["status"] == "failed"
    assert body["failure_reason"] == "plan_unavailable"
    app.close()


def test_clarify_then_answer_same_request(tmp_path: Path) -> None:
    """澄清是"补输入"：同一个 request 里继续，不新开请求、不重复开阶段。"""
    clarify = {"kind": "clarify", "question": "要写入哪个文件？", "options": ["demo.txt"]}
    model = ScriptedModel([clarify, PLAN_A, SUMMARY_A])
    app = build_pes(tmp_path, model=model, with_mcp=False)
    client = TestClient(create_app(app))

    created = client.post("/requests", json={"text": "写个文件", "session_id": "s_c"}).json()
    request_id = created["request_id"]
    assert created["status"] == "needs_input"
    assert created["question"]

    answered = client.post(f"/requests/{request_id}/answer", json={"text": "写 demo.txt，然后删掉"}).json()
    assert answered["request_id"] == request_id
    assert answered["status"] in ("waiting_human", "completed"), answered

    events = _events(client, request_id)
    started = [e for e in events if e["type"] == "stage.started" and e["payload"]["stage"] == "planning"]
    assert len(started) == 1, f"planning 阶段不该重复打开：{len(started)}"
    assert json.dumps(answered, ensure_ascii=False)  # 序列化无损
    app.close()


def test_replay_is_deterministic_and_zero_model(tmp_path: Path) -> None:
    """I8：同一事件流投影两次必须逐字节相同；回放只读事件、不调模型。"""
    client, app = _client(tmp_path, PLAN_A, SUMMARY_A, with_mcp=False)
    created = client.post("/requests", json={"text": "写入 demo.txt 然后删除", "session_id": "s_r"}).json()
    request_id = created["request_id"]
    client.post(
        f"/requests/{request_id}/decision",
        json={"approval_id": created["approval_id"], "decision": "approve"},
    )
    first = client.get(f"/requests/{request_id}").json()
    events = _events(client, request_id)
    assert events

    from jagent.pes.harness.store import EventStore
    from jagent.pes.projection import project

    store = EventStore(tmp_path / "events.db")
    try:
        raw = store.read(run_id=request_id)
        once = json.dumps(project(raw).__dict__, default=str, sort_keys=True, ensure_ascii=False)
        twice = json.dumps(project(raw).__dict__, default=str, sort_keys=True, ensure_ascii=False)
        assert once == twice
        view = project(raw)
        assert view.status == first["status"] == "completed"
        assert view.plan_digest == first["plan_digest"]
    finally:
        store.close()
    app.close()
