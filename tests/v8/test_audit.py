"""D-032 · 运行验证视图（用户需求：LLM 说"完成了"必须可对账）。

会话里模型说"完成了"不算数——``audit.run_verification`` 把那次任务的事件链
整理成「声称 vs 证据」并列视图：每步工具/参数/观测/断言/终态/失效，
加全部模型调用与一致性结论。纯派生、零新存储（数据本来就在 events.db）。
"""

from __future__ import annotations

from jagent.wiring import BuildOptions
from jagent.audit import run_verification
from jagent.contracts import Budget, EventType, IntentType, Plan, ReplyDraft, Step, Verify, plan_to_dict
from jagent.harness.fold import World
from jagent.harness.store import EventStore
from jagent.harness.writer import Writer
from jagent.wiring import build_app
from tests.support import DraftPlanner, FixedRouter


def _write_plan() -> Plan:
    return Plan(
        steps=(
            Step(
                id="write",
                tool="fs.write",
                args={"path": "done.txt", "content": "hi"},
                verify=None,
            ),
        ),
    )


def test_completed_run_claims_match_evidence(tmp_path) -> None:
    """Given 一个真实完成的 run，When 核对，
    Then consistent=true：声称 completed 且每步 passed + 断言 pass，
    每步的工具/参数/观测都在视图里可查。"""
    app = build_app(
        tmp_path,
        options=BuildOptions(
            planner=DraftPlanner([_write_plan(), ReplyDraft(text="写好了。")]),
            router=FixedRouter(IntentType.EXECUTE),
            budget=Budget(auto_approve_tools=("fs.write",)),
        ),
    )
    try:
        out = app.session.handle_turn("写 done.txt")
        assert out.status == "answered"
        run_id = out.run_id
        events = app.store.read()
        view = run_verification(events, run_id)

        assert view["claimed"]["verdict"] == "completed"
        assert view["consistent"] is True, view["problems"]
        assert len(view["steps"]) == 1
        step = view["steps"][0]
        assert step["tool"] == "fs.write"
        assert step["args"] == {"path": "done.txt", "content": "hi"}
        assert step["status"] == "passed"
        assert step["verified"] == "pass"
        assert step["observations"]["ok"] is True
        assert step["attempts"] == 1
    finally:
        app.close()


def test_completed_run_exposes_delivery_in_audit(tmp_path) -> None:
    """最终交付必须能从 run 证据视图查回来，而不是只能按 session 猜。"""
    app = build_app(
        tmp_path,
        options=BuildOptions(
            planner=DraftPlanner([_write_plan(), ReplyDraft(text="写好了。")]),
            router=FixedRouter(IntentType.EXECUTE),
            budget=Budget(auto_approve_tools=("fs.write",)),
        ),
    )
    try:
        out = app.session.handle_turn("写 done.txt")
        assert out.run_id
        view = run_verification(app.store.read(), out.run_id)
        assert view["delivery"]["mode"] == "report"
        assert view["delivery"]["text"] == out.delivery.text
        assert view["delivery"]["text"]
        assert view["delivery"]["artifact_id"]
    finally:
        app.close()


def test_steps_keep_plan_order_not_alphabetical(tmp_path) -> None:
    """验证视图的步骤顺序 = 计划顺序，不是字符串排序（step_10 不在 step_2 前）。"""

    plan = Plan(
        steps=(
            Step(id="step_10", tool="fs.list", args={}),
            Step(id="step_2", tool="fs.list", args={}),
            Step(id="step_1", tool="fs.list", args={}),
        ),
    )
    app = build_app(
        tmp_path,
        options=BuildOptions(planner=DraftPlanner([plan]), router=FixedRouter(IntentType.EXECUTE)),
    )
    try:
        app.session.handle_turn("按顺序列目录")
        run_id = next(iter(app.world.runs))
        view = run_verification(app.store.read(), run_id)
        assert [step["step_id"] for step in view["steps"]] == ["step_10", "step_2", "step_1"]
    finally:
        app.close()


def test_failed_run_exposes_the_failure_evidence(tmp_path) -> None:
    """Given 一个合同失败的 run（命令退出码 3，合同要求 0），
    When 核对，Then 声称 failed、失败步骤的分类与观测可查——失败原因可追溯。"""
    plan = Plan(
        steps=(
            Step(
                id="run",
                tool="shell.exec",
                args={"cmd": 'python -c "import sys; sys.exit(3)"'},
                verify=Verify("exit_code_zero"),
            ),
        ),
    )
    app = build_app(
        tmp_path,
        options=BuildOptions(
            planner=DraftPlanner([plan]),
            router=FixedRouter(IntentType.EXECUTE),
            budget=Budget(auto_approve_tools=("shell.exec",)),
        ),
    )
    try:
        app.session.handle_turn("跑一个会失败的命令")
        run_id = next(iter(app.world.runs))
        view = run_verification(app.store.read(), run_id)

        assert view["claimed"]["verdict"] == "failed"
        assert view["claimed"]["fail_reason"], "失败必须有可追溯原因"
        step = view["steps"][0]
        assert step["status"] == "failed"
        assert step["verified"] == "fail"
        assert step["verification"] == "contract"
        assert step["failure"] is not None and step["failure"]["class"] == "assertion"
        assert step["observations"]["exit_code"] == 3, "失败步骤的观测也要可查"
    finally:
        app.close()


def test_verification_follows_the_amended_plan(tmp_path) -> None:
    """修复（plan.amended）改了步骤参数后，验证视图必须显示**实际执行的**
    amended 参数——证据视图跟随最新计划，否则审计失真（review 发现）。

    注意时序：amend 必须发生在 run 终态之前（I1 终态守卫会吸收迟到的
    plan.amended——那不是失真，是守卫）。手工种子事件按真实修复时序排列。
    """
    plan = Plan(
        steps=(
            Step(
                id="read",
                tool="fs.read",
                args={"path": "doc.md"},
                verify=None,
            ),
        ),
    )
    amended = Plan(
        steps=(
            Step(
                id="read",
                tool="fs.read",
                args={"path": "note.md"},
                verify=None,
            ),
        ),
    )
    writer = Writer(EventStore(tmp_path / "events.db"), World(), "s-audit")
    try:
        run_id = "run-amended"
        writer.emit(
            EventType.RUN_STARTED,
            {"run_id": run_id, "kind": "execute", "env": {"git_commit": "t", "config_hash": "t"}},
            run_id=run_id,
        )
        writer.emit(
            EventType.PLAN_FROZEN,
            {"plan": plan_to_dict(plan), "plan_hash": plan.hash(), "version": 1},
            run_id=run_id,
        )
        # 修复发生在 run **运行中**（I1 允许；终态后才 amend 会被守卫吸收）。
        writer.emit(
            EventType.PLAN_AMENDED,
            {
                "plan": plan_to_dict(amended),
                "plan_hash": amended.hash(),
                "version": 2,
                "reason": "repair",
                "invalidated": [],
            },
            run_id=run_id,
        )
        writer.emit(
            EventType.STEP_STARTED,
            {"step_id": "read", "attempt": 1, "idempotency_key": "k1"},
            run_id=run_id,
            step_id="read",
        )
        writer.emit(
            EventType.STEP_FINISHED,
            {
                "step_id": "read",
                "status": "ok",
                "artifact_refs": [],
                "observations": {"content": "world", "ok": True},
                "attempt": 1,
            },
            run_id=run_id,
            step_id="read",
        )
        writer.emit(
            EventType.STEP_VERIFIED,
            {
                "step_id": "read",
                "result": "pass",
                "checks": [{"postcondition": "observation_present", "passed": True, "detail": "content present"}],
                "reason": "",
                "verification": "contract",
                "postcondition": "observation_present",
            },
            run_id=run_id,
            step_id="read",
        )
        writer.step_to(run_id, "read", "passed", "verification_passed")
        writer.budget(run_id, "steps")
        result = {"verdict": "completed", "summary": "完成"}
        writer.emit(EventType.REPORT_RENDERED, {"result": result}, run_id=run_id)
        writer.emit(EventType.RUN_COMPLETED, {"result": result}, run_id=run_id)

        view = run_verification(writer.store.read(), run_id)

        assert view["steps"][0]["args"]["path"] == "note.md", (
            "证据视图必须跟随实际执行的最新计划（amended），而不是冻结时的旧参数"
        )
    finally:
        writer.store.close()


def test_session_model_calls_are_visible(tmp_path) -> None:
    """D-052：router/planner/reporter 的 model.called 不带 run_id（D-031⑤ token 归会话级），
    但按 run 所属会话投影后，审计视图能看到它们。"""
    writer = Writer(EventStore(tmp_path / "events.db"), World(), "s-audit")
    try:
        run_id = "run_mc"
        writer.emit(
            EventType.RUN_STARTED,
            {"run_id": run_id, "kind": "execute", "env": {"git_commit": "t", "config_hash": "t"}},
            run_id=run_id,
        )
        # 生产路径：model.called 只带 purpose，不带 run_id。
        for purpose in ("router", "planner", "reporter"):
            writer.emit(
                EventType.MODEL_CALLED,
                {
                    "purpose": purpose,
                    "model": "stub",
                    "tokens_in": 10,
                    "tokens_out": 5,
                    "duration_ms": 3,
                    "prompt_chars": 100,
                    "reply_chars": 20,
                },
            )
        view = run_verification(writer.store.read(), run_id)
        assert {c["purpose"] for c in view["session_model_calls"]} == {
            "router",
            "planner",
            "reporter",
        }
    finally:
        writer.store.close()


def test_session_model_calls_exclude_foreign_session(tmp_path) -> None:
    """D-052：别的会话的 model.called 不得串进本 run 的审计视图。"""
    store = EventStore(tmp_path / "events.db")
    own = Writer(store, World(), "s-audit")
    foreign = Writer(store, World(), "s-other")
    try:
        run_id = "run_mc2"
        own.emit(
            EventType.RUN_STARTED,
            {"run_id": run_id, "kind": "execute", "env": {"git_commit": "t", "config_hash": "t"}},
            run_id=run_id,
        )
        own.emit(
            EventType.MODEL_CALLED,
            {
                "purpose": "router",
                "model": "stub",
                "tokens_in": 1,
                "tokens_out": 1,
                "duration_ms": 1,
            },
        )
        foreign.emit(
            EventType.MODEL_CALLED,
            {
                "purpose": "planner",
                "model": "stub",
                "tokens_in": 9,
                "tokens_out": 9,
                "duration_ms": 9,
            },
        )
        view = run_verification(store.read(), run_id)
        assert [c["purpose"] for c in view["session_model_calls"]] == ["router"]
    finally:
        store.close()


def test_original_model_calls_key_stays_empty(tmp_path) -> None:
    """RVW-36 不回退：run 归属的 model_calls 仍为空（model.called 不带 run_id）。"""
    writer = Writer(EventStore(tmp_path / "events.db"), World(), "s-audit")
    try:
        run_id = "run_mc3"
        writer.emit(
            EventType.RUN_STARTED,
            {"run_id": run_id, "kind": "execute", "env": {"git_commit": "t", "config_hash": "t"}},
            run_id=run_id,
        )
        writer.emit(
            EventType.MODEL_CALLED,
            {
                "purpose": "router",
                "model": "stub",
                "tokens_in": 1,
                "tokens_out": 1,
                "duration_ms": 1,
            },
        )
        view = run_verification(writer.store.read(), run_id)
        assert view["model_calls"] == []
        assert len(view["session_model_calls"]) == 1
    finally:
        writer.store.close()


def test_model_calls_scope_label(tmp_path) -> None:
    """D-052：视图声明模型调用的作用域是 session，不冒充 run 级。"""
    writer = Writer(EventStore(tmp_path / "events.db"), World(), "s-audit")
    try:
        run_id = "run_mc4"
        writer.emit(
            EventType.RUN_STARTED,
            {"run_id": run_id, "kind": "execute", "env": {"git_commit": "t", "config_hash": "t"}},
            run_id=run_id,
        )
        view = run_verification(writer.store.read(), run_id)
        assert view["model_calls_scope"] == "session"
    finally:
        writer.store.close()


def test_unknown_run_returns_empty(tmp_path) -> None:
    """Given 不存在的 run_id，When 核对，Then 空视图（调用方自行 404）。"""
    app = build_app(tmp_path)
    try:
        assert run_verification(app.store.read(), "run_missing") == {}
    finally:
        app.close()
