"""Bug 回归：对应 docs/jagent-open-work.md §八 的 B2 / B5 / B6 / B7 / B8 / B9 / B10 / B11。

**先红后绿**：这些用例在修复前必须失败；修完必须全绿。
每个用例只断言"用户/运维能观察到的事实"，不测内部实现细节。
"""

from __future__ import annotations

import json
import threading
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from jagent.pes.contracts import EventType
from jagent.pes.model import ModelReply, ScriptedModel
from jagent.pes.pipeline import RequestSpec
from jagent.pes.contracts import FailureClass
from jagent.pes.wiring import build_pes, create_app

PLAN_WRITE = {
    "kind": "plan",
    "rationale": "写一个文件",
    "tasks": [
        {"key": "t1", "capability": "fs_write", "args": {"path": "b.txt", "content": "x"}, "depends_on": []}
    ],
}
PLAN_READ_MISSING = {
    "kind": "plan",
    "rationale": "读一个不存在的文件",
    "tasks": [
        {"key": "t1", "capability": "fs_read", "args": {"path": "nope.txt"}, "depends_on": []}
    ],
}
SUMMARY_OK = {
    "conclusion": "已写入 b.txt。",
    "reasons": [{"text": "写入通过读回校验", "kind": "sourced", "ref": "step:t1"}],
}
SUMMARY_FAIL = {"conclusion": "读取失败。", "reasons": [{"text": "步骤未通过", "kind": "inferred"}]}


def _app(tmp_path: Path, replies: list) -> tuple[object, TestClient]:
    app = build_pes(tmp_path, model=ScriptedModel(replies), with_mcp=False)
    return app, TestClient(create_app(app))


def _events(app: object, request_id: str) -> list:
    return app.deps.store.read(run_id=request_id) if hasattr(app, "deps") else app.store.read(run_id=request_id)


# --------------------------------------------------------------------------- #
# B9 / B10 / B11：一次失败运行里就能观察到的三件事
# --------------------------------------------------------------------------- #
def test_step_finished_carries_duration_ms(tmp_path: Path) -> None:
    """B9：步骤耗时必须进事件，否则运行台无法显示慢步。"""
    app, client = _app(tmp_path, [PLAN_WRITE, SUMMARY_OK])
    try:
        run_id = client.post("/chat", json={"text": "写文件", "session_id": "s9"}).json()["run_id"]
        finished = [e for e in _events(app, run_id) if e.type is EventType.STEP_FINISHED]
        assert finished, "应当有 step.finished"
        assert all(isinstance(e.payload.get("duration_ms"), int) for e in finished), finished[0].payload
    finally:
        app.close()


def test_budget_consumed_emitted_per_step(tmp_path: Path) -> None:
    """B10：每步都要落 budget.consumed，否则预算永远是空的。"""
    app, client = _app(tmp_path, [PLAN_WRITE, SUMMARY_OK])
    try:
        run_id = client.post("/chat", json={"text": "写文件", "session_id": "s10"}).json()["run_id"]
        consumed = [e for e in _events(app, run_id) if e.type is EventType.BUDGET_CONSUMED]
        assert consumed, "应当有 budget.consumed"
        assert all(e.payload.get("kind") == "step" for e in consumed)
        view = client.get(f"/requests/{run_id}").json()
        assert view["budget"], f"投影里的预算不该为空: {view['budget']}"
    finally:
        app.close()


def test_commitment_decision_carries_plan_version(tmp_path: Path) -> None:
    """B11：裁决必须带计划版本，否则两次失败看起来像重复。"""
    app, client = _app(tmp_path, [PLAN_READ_MISSING, PLAN_READ_MISSING])
    try:
        run_id = client.post("/chat", json={"text": "读文件", "session_id": "s11"}).json()["run_id"]
        decided = [e for e in _events(app, run_id) if e.type is EventType.COMMITMENT_DECIDED]
        assert decided, "确定性失败必须产生裁决"
        versions = [e.payload.get("plan_version") for e in decided]
        assert versions == [1, 2], versions  # 第一次失败在 v1，replan 后第二次失败在 v2
    finally:
        app.close()


# --------------------------------------------------------------------------- #
# B8：token 必须来自模型回复
# --------------------------------------------------------------------------- #
def test_model_called_records_real_tokens(tmp_path: Path) -> None:
    """B8：适配器解析了 usage，pipeline 不能把它扔掉。"""
    plan = ModelReply(text=json.dumps(PLAN_WRITE, ensure_ascii=False), tokens_in=111, tokens_out=22)
    summary = ModelReply(text=json.dumps(SUMMARY_OK, ensure_ascii=False), tokens_in=33, tokens_out=44)
    app, client = _app(tmp_path, [plan, summary])
    try:
        run_id = client.post("/chat", json={"text": "写文件", "session_id": "s8"}).json()["run_id"]
        calls = [e for e in _events(app, run_id) if e.type is EventType.MODEL_CALLED]
        assert calls, "应当有 model.called"
        assert calls[0].payload["tokens_in"] == 111
        assert calls[0].payload["tokens_out"] == 22
        assert calls[-1].payload["tokens_in"] == 33
    finally:
        app.close()


# --------------------------------------------------------------------------- #
# B7：会话记忆要写进去
# --------------------------------------------------------------------------- #
def test_session_memory_gets_written(tmp_path: Path) -> None:
    """B7：收口后把结论写进会话记忆，否则 /sessions/{id}/memory 永远是 {}。"""
    app, client = _app(tmp_path, [PLAN_WRITE, SUMMARY_OK])
    try:
        client.post("/chat", json={"text": "写文件", "session_id": "s7"})
        memory = client.get("/sessions/s7/memory").json()["memory"]
        assert memory.get("last_conclusion") == "已写入 b.txt。", memory
    finally:
        app.close()


# --------------------------------------------------------------------------- #
# B6：损伤只算下游，REPAIR 必须可达
# --------------------------------------------------------------------------- #
def test_damage_excludes_self_and_repair_is_reachable() -> None:
    """B6：失败步自身不算损伤；浅损伤的断言失败应走 repair 而不是永远 replan。"""
    from jagent.pes.commitment import decide, graph_damage
    from jagent.pes.types import CommitmentPolicy

    # t1 → t2 → t3，失败在 t3：下游 0 步 → 损伤 0
    graph = {"t1": set(), "t2": {"t1"}, "t3": {"t2"}}
    assert graph_damage(graph, "t3") == 0.0
    assert graph_damage(graph, "t1") == pytest.approx(2 / 3)  # 下游 t2/t3 失效，总 3 步

    info = decide(
        policy=CommitmentPolicy(),
        graph=graph,
        step_id="t3",
        failure=FailureClass.ASSERTION,
        attempt=1,
        repairs=0,
    )
    assert info.decision == "repair", info


# --------------------------------------------------------------------------- #
# B5：跨步绑定要容错
# --------------------------------------------------------------------------- #
def test_binding_tolerates_plural_and_brackets() -> None:
    """B5：真实返回是 data.item，计划写成 data.items[0] 也要能解析到。"""
    from jagent.pes.harness.binding import resolve

    upstream = {"data": {"item": [{"thscode": "600519.SH", "name": "贵州茅台"}]}}
    assert resolve("t1.data.item.0.thscode", {"t1": upstream}) == "600519.SH"
    assert resolve("t1.data.items[0].thscode", {"t1": upstream}) == "600519.SH"
    assert resolve("t1.data.item[0].thscode", {"t1": upstream}) == "600519.SH"


def test_binding_reports_available_keys() -> None:
    """B5：解析不了时要给出可用键，而不是一句 not found。"""
    from jagent.pes.harness.binding import BindingError, resolve

    with pytest.raises(BindingError) as excinfo:
        resolve("t1.data.zzz", {"t1": {"data": {"item": []}}})
    assert "available" in str(excinfo.value).lower()


# --------------------------------------------------------------------------- #
# B2：取消必须协作，不能把事件流写脏
# --------------------------------------------------------------------------- #
class _BlockingPlanModel:
    """第一次调用阻塞，直到测试放行——用来把 pipeline 卡在 Planning 阶段。"""

    def __init__(self, plan: dict) -> None:
        self.plan = plan
        self.entered = threading.Event()
        self.release = threading.Event()
        self.calls = 0

    def complete(self, *, system: str, prompt: str, temperature: float = 0.0) -> ModelReply:
        self.calls += 1
        if self.calls == 1:
            self.entered.set()
            self.release.wait(timeout=15)
        return ModelReply(text=json.dumps(self.plan, ensure_ascii=False))


def test_cancel_during_planning_settles_cleanly(tmp_path: Path) -> None:
    """B2：规划中取消 → 不再冻结计划、不再开执行阶段、无非法转移。"""
    model = _BlockingPlanModel(PLAN_WRITE)
    app = build_pes(tmp_path, model=model, with_mcp=False)
    try:
        outcome: dict[str, object] = {}

        def run() -> None:
            outcome["result"] = app.pipeline.handle(RequestSpec(text="写文件", session_id="s2"))

        thread = threading.Thread(target=run, daemon=True)
        thread.start()
        assert model.entered.wait(timeout=15), "模型未被调用"
        request_id = next(iter(app.pipeline.deps.cancel_events))
        app.pipeline.cancel(request_id, "user cancelled")
        model.release.set()
        thread.join(timeout=30)

        events = app.store.read(run_id=request_id)
        types = [e.type for e in events]
        assert EventType.CANCEL_REQUESTED in types, types
        assert types[-1] is EventType.RUN_CANCELLED, types
        assert EventType.PLAN_FROZEN not in types, "取消后不该再冻结计划"
        assert EventType.RUN_TRANSITION_REJECTED not in types, "取消后不该产生非法转移"

        view = app.pipeline._view(request_id)
        assert view.status == "cancelled", view.status
    finally:
        app.close()


def test_cancel_is_idempotent(tmp_path: Path) -> None:
    """B2：重复取消不写第二条终态（挂起中的请求最容易被点两次）。"""
    plan_delete = {
        "kind": "plan",
        "rationale": "删除文件（不可逆，必须审批）",
        "tasks": [
            {"key": "t1", "capability": "fs_delete", "args": {"path": "gone.txt"}, "depends_on": []}
        ],
    }
    app, client = _app(tmp_path, [plan_delete, SUMMARY_OK])
    try:
        reply = client.post("/chat", json={"text": "删掉 gone.txt", "session_id": "s2b"}).json()
        assert reply["status"] == "waiting_human", reply["status"]
        run_id = reply["run_id"]

        app.pipeline.cancel(run_id)
        app.pipeline.cancel(run_id)

        events = app.store.read(run_id=run_id)
        cancelled = [e for e in events if e.type is EventType.RUN_CANCELLED]
        requested = [e for e in events if e.type is EventType.CANCEL_REQUESTED]
        assert len(requested) == 1, len(requested)
        assert len(cancelled) == 1, len(cancelled)
        assert events[-1].type is EventType.RUN_CANCELLED
        assert app.pipeline._view(run_id).status == "cancelled"
    finally:
        app.close()

def test_approval_payload_mismatch_is_refused() -> None:
    """H4/B12：批准记录的载荷摘要与当前计划不一致时必须拒绝恢复。

    挂起期间计划若被改写，"批准"就不再代表人看过的那份参数。
    """
    from jagent.pes.contracts import Event, digest_of
    from jagent.pes.pipeline import _approval_payload_changed

    def ev(seq: int, kind: EventType, payload: dict) -> Event:
        return Event(
            event_id=f"e{seq}",
            seq=seq,
            type=kind,
            payload=payload,
            session_id="s",
            step_id=None,
            at=float(seq),
        )

    approved_args = {"path": "victim.txt"}
    frozen_with = lambda args: {  # noqa: E731 - 测试里就要短
        "plan": {
            "steps": [
                {"id": "t1", "tool": "fs.delete", "args": args, "depends_on": [], "gated": True}
            ],
            "version": 1,
        },
        "plan_hash": "h",
        "version": 1,
    }
    approval = {"step_id": "t1", "payload_hash": digest_of(approved_args)}

    same = [
        ev(1, EventType.PLAN_FROZEN, frozen_with(approved_args)),
        ev(2, EventType.APPROVAL_REQUESTED, {**approval, "token": "tok"}),
    ]
    assert _approval_payload_changed(same, approval) is False

    tampered = [
        ev(1, EventType.PLAN_FROZEN, frozen_with({"path": "attacker.txt"})),
        ev(2, EventType.APPROVAL_REQUESTED, {**approval, "token": "tok"}),
    ]
    assert _approval_payload_changed(tampered, approval) is True
