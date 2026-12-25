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
    "tasks": [{"key": "t1", "capability": "fs_write", "args": {"path": "b.txt", "content": "x"}, "depends_on": []}],
}
PLAN_READ_MISSING = {
    "kind": "plan",
    "rationale": "读一个不存在的文件",
    "tasks": [{"key": "t1", "capability": "fs_read", "args": {"path": "nope.txt"}, "depends_on": []}],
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

    def complete(
        self,
        *,
        system: str,
        prompt: str,
        temperature: float = 0.0,
        thinking: str = "inherit",
    ) -> ModelReply:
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
        "tasks": [{"key": "t1", "capability": "fs_delete", "args": {"path": "gone.txt"}, "depends_on": []}],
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
            "steps": [{"id": "t1", "tool": "fs.delete", "args": args, "depends_on": [], "gated": True}],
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


# --------------------------------------------------------------------------- #
# B13：引用语法要覆盖模型的常见写法（负下标 / 单列表容器下钻）
# --------------------------------------------------------------------------- #
def test_binding_supports_negative_index() -> None:
    """B13：`[-1]` 与 `.-1` 都是"最后一个"，必须能解析（真实日期序列常用）。"""
    from jagent.pes.harness.binding import resolve

    roots = {"t2": {"data": {"item": [{"date_ms": 1}, {"date_ms": 2}]}}}
    assert resolve("t2.data.item[-1].date_ms", roots) == 2
    assert resolve("t2.data.item.-1.date_ms", roots) == 2
    assert resolve("t2.data.item[0].date_ms", roots) == 1


def test_binding_resolves_quoted_dotted_key() -> None:
    """output_files 的键就是带点文件名；引号内必须整体当一个键。"""
    from jagent.pes.harness.binding import resolve

    roots = {
        "t4": {
            "output_files": {
                "outputs/green-sketch-apis.md": "# APIs",
                "outputs/result.json": "{}",
            }
        }
    }
    assert resolve("{{t4.output_files['outputs/green-sketch-apis.md']}}", roots) == "# APIs"
    assert resolve('t4.output_files["outputs/green-sketch-apis.md"]', roots) == "# APIs"
    assert resolve("t4.output_files.'outputs/green-sketch-apis.md'", roots) == "# APIs"


def test_binding_drills_into_single_list_container() -> None:
    """B13：模型写 `data.0`、真实是 `data.item[0]` 时，唯一列表容器自动下钻。"""
    from jagent.pes.harness.binding import resolve

    roots = {"t2": {"data": {"item": [{"v": 7}], "timestamp": 1}}}
    assert resolve("t2.data.0.v", roots) == 7


def test_binding_out_of_range_reports_usable_range() -> None:
    """B13：越界要报可用范围，而不是把它当成字段名去找。"""
    from jagent.pes.harness.binding import BindingError, resolve

    with pytest.raises(BindingError) as excinfo:
        resolve("t2.data.item[-9]", {"t2": {"data": {"item": [1, 2]}}})
    message = str(excinfo.value)
    assert "越界" in message and "2" in message, message


def test_binding_coerces_value_to_declared_type() -> None:
    """B14：模型绑出来的值可能带空白/换行（shell stdout），工具要整数就得对齐。"""
    from jagent.pes.harness.binding import coerce_to_schema

    schema = {
        "properties": {
            "start": {"type": "integer"},
            "thscode": {"type": "string"},
            "flag": {"type": "boolean"},
        }
    }
    got = coerce_to_schema({"start": " 1765468800000\n", "thscode": 588170, "flag": "true"}, schema)
    assert got == {"start": 1765468800000, "thscode": "588170", "flag": True}


def test_binding_coercion_failure_is_diagnostic() -> None:
    """B14：类型对不上要报"需要什么、得到什么"，而不是丢给工具判 invalid_args。"""
    from jagent.pes.harness.binding import BindingError, coerce_to_schema

    with pytest.raises(BindingError) as excinfo:
        coerce_to_schema({"start": "abc"}, {"properties": {"start": {"type": "integer"}}})
    assert "integer" in str(excinfo.value), str(excinfo.value)


@pytest.mark.parametrize(
    ("value", "expected"),
    [(200, 200), ("200", 200), (" 200\n", 200), (None, None)],
)
def test_binding_coerces_nullable_integer_union(value: object, expected: object) -> None:
    """JSON Schema 的联合类型是声明列表，不能直接当 dict 的 key。"""
    from jagent.pes.harness.binding import coerce_to_schema

    schema = {"properties": {"max_lines": {"type": ["null", "integer"]}}}
    assert coerce_to_schema({"max_lines": value}, schema) == {"max_lines": expected}


def test_binding_rejects_uncoercible_nullable_integer_union() -> None:
    from jagent.pes.harness.binding import BindingError, coerce_to_schema

    schema = {"properties": {"max_lines": {"type": ["integer", "null"]}}}
    with pytest.raises(BindingError, match="integer"):
        coerce_to_schema({"max_lines": "abc"}, schema)


def test_binding_leaves_non_scalar_union_unchanged() -> None:
    from jagent.pes.harness.binding import coerce_to_schema

    schema = {"properties": {"payload": {"type": ["object", "null"]}}}
    payload = {"items": [1, 2]}
    assert coerce_to_schema({"payload": payload}, schema) == {"payload": payload}


def test_shape_sample_marks_optional_keys() -> None:
    """B15：列表元素结构不一致时，样本要标出"某些元素没有这个键"。

    真实个案：交易日历最后一项只有 date、没有 date_ms；样本只展示第一个元素时，
    Planning 会以为 date_ms 一定存在（于是写 item[-1].date_ms 必然失败）。
    """
    from jagent.pes.harness.binding import describe_shape

    shape = describe_shape([{"date": "x", "date_ms": 1}, {"date": "y"}])
    assert shape == [{"date": "str", "date_ms": "int?"}], shape


def test_shape_sample_keeps_uniform_keys_plain() -> None:
    """B15：结构一致时不要加问号，避免噪声。"""
    from jagent.pes.harness.binding import describe_shape

    assert describe_shape([{"a": 1}, {"a": 2}]) == [{"a": "int"}]


# --------------------------------------------------------------------------- #
# F1：原始事件查看器要能看到时间与步骤归属
# --------------------------------------------------------------------------- #
def test_events_endpoint_carries_time_and_step(tmp_path: Path) -> None:
    """F1：事件接口必须带 `at` / `step_id`，否则界面只能看 seq，看不出卡点。"""
    app, client = _app(tmp_path, [PLAN_WRITE, SUMMARY_OK])
    try:
        run_id = client.post("/chat", json={"text": "写文件", "session_id": "f1"}).json()["run_id"]
        events = client.get(f"/requests/{run_id}/events").json()["events"]
        assert events, "原始事件不该为空"
        assert all(isinstance(event["at"], float) and event["at"] > 0 for event in events), events[0]
        finished = [event for event in events if event["type"] == EventType.STEP_FINISHED.value]
        assert finished and finished[0]["step_id"] == "t1", finished[:1]
    finally:
        app.close()


def test_console_control_exposes_rejection_reasons(tmp_path: Path) -> None:
    """F3：被拒原因要能从控制面展开（issues 是带 code/detail 的字典，不是一句话）。"""
    bad_plan = {
        "kind": "plan",
        "rationale": "用不存在的能力",
        "tasks": [{"key": "t1", "capability": "no_such_capability", "args": {}, "depends_on": []}],
    }
    app, client = _app(tmp_path, [bad_plan, PLAN_WRITE, SUMMARY_OK])
    try:
        run_id = client.post("/chat", json={"text": "写文件", "session_id": "f3"}).json()["run_id"]
        control = client.get(f"/api/runs/{run_id}/console").json()["control"]
        rejections = control["plan_rejections"]
        assert rejections, "坏计划必须落 plan.rejected"
        issue = rejections[0]["issues"][0]
        assert isinstance(issue, dict), issue
        assert "unknown_capability" in (issue.get("code"), issue.get("kind")), issue
        assert issue.get("detail"), issue
        assert len(control["plan_attempts"]) == 2, control["plan_attempts"]
    finally:
        app.close()


def test_plan_rejection_projection_carries_plan_version(tmp_path: Path) -> None:
    """R8：replan 被拒用 `plan_version`，投影不能把它当成草案 `attempt`。"""
    from jagent.pes.contracts import EventDraft
    from jagent.pes.projection import project

    app = build_pes(tmp_path, with_mcp=False)
    try:
        app.store.append(
            [
                EventDraft(
                    type=EventType.PLAN_REJECTED,
                    payload={
                        "run_id": "r1",
                        "plan_version": 2,
                        "plan_hash": "h",
                        "issues": [{"code": "reference", "detail": "x"}],
                    },
                    session_id="s1",
                )
            ]
        )
        view = project(app.store.read(run_id="r1"))
        assert view.plan_rejections[0]["plan_version"] == 2
        assert view.plan_rejections[0]["attempt"] is None

        # 旧流兼容：只有 attempt 的老事件仍能投影。
        app.store.append(
            [
                EventDraft(
                    type=EventType.PLAN_REJECTED,
                    payload={
                        "run_id": "r2",
                        "attempt": 2,
                        "plan_hash": "h",
                        "issues": [{"kind": "reference", "detail": "legacy"}],
                    },
                    session_id="s1",
                )
            ]
        )
        legacy = project(app.store.read(run_id="r2"))
        assert legacy.plan_rejections[0]["attempt"] == 2
        assert legacy.plan_rejections[0]["plan_version"] is None
    finally:
        app.close()


def test_replan_updates_projection_plan_and_step_status(tmp_path: Path) -> None:
    """R8/第六轮：PLAN_REVISED 更新计划版本与步骤投影，修订后步骤均完成。"""
    from jagent.pes.projection import project

    plan_v1 = {
        "kind": "plan",
        "rationale": "先写再读一个不存在的文件",
        "tasks": [
            {"key": "t1", "capability": "fs_write", "args": {"path": "a.txt", "content": "x"}, "depends_on": []},
            {"key": "t2", "capability": "fs_read", "args": {"path": "nope.txt"}, "depends_on": ["t1"]},
        ],
    }
    plan_v2 = {
        "kind": "plan",
        "rationale": "改成读回刚写的文件",
        "tasks": [
            {"key": "t1", "capability": "fs_write", "args": {"path": "a.txt", "content": "x"}, "depends_on": []},
            {"key": "t2", "capability": "fs_read", "args": {"path": "a.txt"}, "depends_on": ["t1"]},
        ],
    }
    summary = {
        "conclusion": "已写入。",
        "reasons": [{"text": "读回通过", "kind": "sourced", "ref": "step:t2"}],
    }
    app = build_pes(tmp_path, model=ScriptedModel([plan_v1, plan_v2, summary]), with_mcp=False)
    try:
        client = TestClient(create_app(app))
        run_id = client.post("/chat", json={"text": "写再读", "session_id": "fold-v2"}).json()["run_id"]
        events = app.store.read(run_id=run_id)
        revised_events = [event for event in events if event.type.value == "plan.revised"]
        assert revised_events
        assert revised_events[0].payload.get("tool_snapshot"), "plan.revised 必须刷新工具契约快照"
        view = project(events)
        assert view.plan_version == 2, view.plan_version
        assert view.step_order == ["t1", "t2"]
        assert view.steps["t1"].status == "passed", view.steps["t1"].status
        assert view.steps["t2"].status == "passed", view.steps["t2"].status
        assert view.status == "completed", view.status
    finally:
        app.close()


def test_read_skips_removed_legacy_events(tmp_path: Path) -> None:
    """第六轮：旧账本里的已删事件仍参与哈希链校验，但不进入投影。"""
    import json

    from jagent.pes.contracts import EventDraft
    from jagent.pes.harness.store import EventStore, _digest

    store = EventStore(tmp_path / "events.db")
    try:
        first = store.append([EventDraft(EventType.RUN_STARTED, {"run_id": "r1", "kind": "x", "env": {}}, "s1")])[0]
        legacy_payload = {"run_id": "r1", "text_hash": "x"}
        legacy_seq = first.seq + 1
        legacy_digest = _digest(first.digest, legacy_seq, "turn.received", legacy_payload)
        store._conn.execute(
            "INSERT INTO events (seq, event_id, type, payload, session_id, at, schema_version, digest)"
            " VALUES (?,?,?,?,?,?,?,?)",
            (
                legacy_seq,
                "legacy",
                "turn.received",
                json.dumps(legacy_payload),
                "s1",
                first.at + 1,
                3,
                legacy_digest,
            ),
        )
        store._conn.commit()
        events = store.read(run_id="r1")
        assert [event.type for event in events] == [EventType.RUN_STARTED]
    finally:
        store.close()


def test_plan_rejected_requires_positive_integer_identity(tmp_path: Path) -> None:
    """R8：attempt / plan_version 必须是正整数，字符串版本不能写进新事件。"""
    from jagent.pes.contracts import EventDraft, validate_draft

    for payload in (
        {"plan_version": "2", "issues": [], "plan_hash": "h"},
        {"attempt": 0, "issues": [], "plan_hash": "h"},
        {"issues": [], "plan_hash": "h"},
    ):
        with pytest.raises(ValueError):
            validate_draft(EventDraft(type=EventType.PLAN_REJECTED, payload=payload, session_id="s1"))


def test_replan_rejection_carries_plan_version_and_reason(tmp_path: Path, monkeypatch) -> None:
    """R7/R8：replan 被引用校验拒时，事件带 plan_version，失败原因用 replan_reason。"""
    plan_read_missing = {
        "kind": "plan",
        "rationale": "读不存在的文件",
        "tasks": [{"key": "t1", "capability": "fs_read", "args": {"path": "nope.txt"}, "depends_on": []}],
    }
    bad_replan = {
        "kind": "plan",
        "rationale": "引用一个不存在的字段",
        "tasks": [
            {"key": "t1", "capability": "fs_write", "args": {"path": "a.txt", "content": "x"}, "depends_on": []},
            {
                "key": "t2",
                "capability": "fs_write",
                "args": {"path": "{{t1.data.nope}}", "content": "y"},
                "depends_on": ["t1"],
            },
        ],
    }
    app = build_pes(tmp_path, model=ScriptedModel([plan_read_missing, bad_replan]), with_mcp=False)
    schema = {"type": "object", "properties": {"data": {"type": "object", "properties": {"path": {"type": "string"}}}}}
    monkeypatch.setattr(app.pipeline, "_tool_schemas", lambda: {"fs.write": schema, "fs.read": schema})
    try:
        client = TestClient(create_app(app))
        run_id = client.post("/chat", json={"text": "读再写", "session_id": "r7"}).json()["run_id"]
        events = app.store.read(run_id=run_id)
        rejected = [event for event in events if event.type.value == "plan.rejected"]
        assert len(rejected) == 1, [event.type.value for event in events]
        assert rejected[0].payload["plan_version"] == 2, rejected[0].payload
        assert "attempt" not in rejected[0].payload, rejected[0].payload
        failed = [event for event in events if event.type.value == "run.failed"]
        assert failed and failed[-1].payload["reason"] == "replan_rejected:reference", failed[-1].payload
    finally:
        app.close()


def test_writeback_endpoint_returns_payload(tmp_path: Path) -> None:
    """F4：控制面只有摘要，写回正文要能从 `/requests/{id}/writeback` 取到。"""
    app, client = _app(tmp_path, [PLAN_WRITE, SUMMARY_OK])
    try:
        run_id = client.post("/chat", json={"text": "写文件", "session_id": "f4"}).json()["run_id"]
        control = client.get(f"/api/runs/{run_id}/console").json()["control"]
        assert control["writebacks"], "有副作用的计划必须写回"
        assert control["writebacks"][0]["target"] == "content_status"

        response = client.get(f"/requests/{run_id}/writeback")
        assert response.status_code == 200
        payload = json.loads(response.text)
        assert "content_status" in payload, payload
        assert json.loads(payload["content_status"])["conclusion"] == SUMMARY_OK["conclusion"]
    finally:
        app.close()


def test_unknown_request_endpoints_answer_404(tmp_path: Path) -> None:
    """F1/F4：未知请求要 404；"空事件 200 / 空写回 200" 会让前端分不清真假。"""
    app, client = _app(tmp_path, [PLAN_WRITE, SUMMARY_OK])
    try:
        assert client.get("/requests/req_nope/events").status_code == 404
        assert client.get("/requests/req_nope/writeback").status_code == 404
    finally:
        app.close()


def test_run_started_env_records_model_and_reference_policy(tmp_path: Path) -> None:
    """按模型统计误拒率 / AB 对比需要 `run.started.env` 里的模型与严格度口径。"""
    app = build_pes(
        tmp_path,
        model=ScriptedModel([PLAN_WRITE, SUMMARY_OK]),
        with_mcp=False,
        env={"LLM_MODEL_NAME": "demo-model"},
    )
    try:
        client = TestClient(create_app(app))
        run_id = client.post("/chat", json={"text": "写文件", "session_id": "env"}).json()["run_id"]
        started = app.store.read(run_id=run_id)[0]
        env = started.payload["env"]
        assert env["model"] == "demo-model", env
        assert env["reference_policy"] == "x1-closed+y1", env
    finally:
        app.close()


def test_reload_respects_with_mcp_false(tmp_path: Path, monkeypatch) -> None:
    """R5：hermetic 实例的 reload 不能去 discover 真实 MCP（测试/回放不该打网络）。"""
    import jagent.pes.wiring as wiring

    def _boom(*args, **kwargs):
        raise AssertionError("with_mcp=False 的实例不该 discover MCP")

    monkeypatch.setattr(wiring, "discover_mcp_tools", _boom)
    app = build_pes(tmp_path, model=ScriptedModel([]), with_mcp=False)
    try:
        assert app.with_mcp is False
        catalog = app.reload()
        assert "fs_write" in catalog, sorted(catalog.snapshot())
        assert app.pipeline.deps.catalog is catalog
    finally:
        app.close()


def test_binding_guards_millisecond_unit() -> None:
    """B16：声明是"毫秒时间戳"的整数，传 YYYYMMDD 要当场指出单位不符。

    真实个案：模型把交易日历的 `date`（20251219）塞进 `start`（毫秒），
    类型是整数、语义不是时间戳，工具只会回 "Invalid parameter format"。
    """
    from jagent.pes.harness.binding import BindingError, coerce_to_schema

    schema = {"properties": {"start": {"type": "integer", "description": "必填，起始时间，毫秒 Unix 时间戳"}}}
    assert coerce_to_schema({"start": "1765468800000"}, schema) == {"start": 1765468800000}
    with pytest.raises(BindingError) as excinfo:
        coerce_to_schema({"start": "20251219"}, schema)
    assert "毫秒" in str(excinfo.value), str(excinfo.value)
