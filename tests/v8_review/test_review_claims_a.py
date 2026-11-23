r"""第二轮评审 · 主结论缺陷复现（A 组）。

对应 RVW-23…RVW-29 的存留面：amend 当 approve、大整数摘要碰撞、墙钟预算
不累计、approved 集合无对账（数字对账语法已随 D-057 退役——原 RVW-25/27
两条由槽位渲染构造性消灭，测试随之退役）。全部走公开契约，生产代码不改。
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace


from starlette.testclient import TestClient

from jagent.api import create_app
from jagent.app.outcome import TurnOutcome
from jagent.app.runner import RunOutcome
from jagent.contracts import EventType, Plan, Step, digest_of
from jagent.harness.human import HumanCenter
from jagent.harness.reconcile import reconcile_in_doubt
from jagent.wiring import build_app

from .conftest import start_run


# --------------------------------------------------------------------------- #
# RVW-23 amend 决策被折叠成 approve
# --------------------------------------------------------------------------- #


def _waiting_app(tmp_path: Path) -> tuple[object, object]:
    root = tmp_path / "app"
    root.mkdir(parents=True, exist_ok=True)
    app = build_app(root)
    plan = Plan(steps=(Step(id="s1", tool="fs.read", args={"path": "x"}),))
    start_run(app.writer, "r_amend", plan=plan)
    HumanCenter(app.writer).request("r_amend", "s1", "payload-hash")
    return app, app.world.runs["r_amend"].approval["token"]


def test_amend_decision_is_not_executed_as_approve(tmp_path: Path, monkeypatch) -> None:
    app, token = _waiting_app(tmp_path)
    try:
        resumed: list[object] = []

        def fake_resume(*args, **kwargs):
            resumed.append((args, kwargs))
            return RunOutcome(run_id="r_amend", status="waiting_human")

        monkeypatch.setattr(app.session.runner, "resume", fake_resume)

        outcome = app.session.resume_run("r_amend", "amend")

        assert resumed == [], "人选了「修改」，Session 却像「同意」一样直接恢复执行（用原参数）"
        assert outcome.status == "waiting_human"
        run = app.world.runs["r_amend"]
        assert run.status == "waiting_human", "amend 把 run 偷偷置成 running，之后再也无人收尾"
        assert run.approval and run.approval["token"] == token, "amend 不应消耗审批 token"

        events = app.store.read(run_id="r_amend")
        assert not [e for e in events if e.type is EventType.RUN_RESUMED], "amend 写了假的 run.resumed"
        assert not [
            e
            for e in events
            if e.type is EventType.APPROVAL_RESOLVED and e.payload.get("applied") is True
        ], "amend 写了假的 applied:true 批准事实"
        recorded = [
            e
            for e in events
            if e.type is EventType.APPROVAL_RESOLVED and e.payload.get("decision") == "amend"
        ]
        assert recorded and recorded[-1].payload["applied"] is False, "amend 没有留下未生效事实"
    finally:
        app.close()


def test_amend_then_approve_reaches_terminal(tmp_path: Path, monkeypatch) -> None:
    app, _token = _waiting_app(tmp_path)
    try:
        app.session.resume_run("r_amend", "amend")
        resumed: list[object] = []

        def fake_resume(*args, **kwargs):
            resumed.append((args, kwargs))
            return RunOutcome(run_id="r_amend", status="completed")

        def fake_finalize(*args, **kwargs):
            return TurnOutcome(status="answered", run_id="r_amend", text="done")

        monkeypatch.setattr(app.session.runner, "resume", fake_resume)
        monkeypatch.setattr(app.session, "_finalize_terminal", fake_finalize)

        outcome = app.session.resume_run("r_amend", "approve")

        assert outcome.status == "answered"
        assert len(resumed) == 1
        assert resumed[0][1]["approved_steps"] == frozenset({"s1"})
    finally:
        app.close()


def test_amend_then_reject_fails_the_run(tmp_path: Path) -> None:
    app, _token = _waiting_app(tmp_path)
    try:
        app.session.resume_run("r_amend", "amend")
        outcome = app.session.resume_run("r_amend", "reject")

        assert outcome.status == "answered"
        run = app.world.runs["r_amend"]
        assert run.status == "failed"
        assert run.steps["s1"].status == "skipped"
        assert [
            e for e in app.store.read(run_id="r_amend") if e.type is EventType.RUN_FAILED
        ][-1].payload["reason"] == "rejected_by_human"
    finally:
        app.close()


def test_amend_then_cancel_writes_the_waiting_branch_fact(tmp_path: Path) -> None:
    app, _token = _waiting_app(tmp_path)
    try:
        app.session.resume_run("r_amend", "amend")
        app.session.cancel_run("r_amend")

        assert app.world.runs["r_amend"].status == "cancelled"
        assert [
            e for e in app.store.read(run_id="r_amend") if e.type is EventType.RUN_CANCELLED
        ], "等待态取消必须落 run.cancelled，而不是无人消费的协作标记"
    finally:
        app.close()


def test_amend_then_ttl_expiry_cancels_the_run(tmp_path: Path) -> None:
    app, _token = _waiting_app(tmp_path)
    try:
        app.session.resume_run("r_amend", "amend")
        app.world.runs["r_amend"].approval["expires_at"] = 1.0
        app.session._reap_expired_approvals()

        assert app.world.runs["r_amend"].status == "cancelled"
        assert [
            e for e in app.store.read(run_id="r_amend") if e.type is EventType.RUN_CANCELLED
        ][-1].payload["reason"] == "ttl_expired"
    finally:
        app.close()


def test_api_still_offers_the_gate_after_amend(tmp_path: Path) -> None:
    app, _token = _waiting_app(tmp_path)
    try:
        app.session.resume_run("r_amend", "amend")
        api = create_app(root=app.root, app=app)
        with TestClient(api) as client:
            run_response = client.get("/runs/r_amend")
            assert run_response.status_code == 200
            assert run_response.json()["needs_human"] is True

            amend_response = client.post("/runs/r_amend/decision", json={"decision": "amend"})
            assert amend_response.status_code == 400
    finally:
        app.close()


def test_two_consecutive_amends_keep_approval_and_waiting_state(tmp_path: Path) -> None:
    app, token = _waiting_app(tmp_path)
    try:
        app.session.resume_run("r_amend", "amend")
        app.session.resume_run("r_amend", "amend")

        run = app.world.runs["r_amend"]
        assert run.status == "waiting_human"
        assert run.approval["token"] == token
        assert not [e for e in app.store.read(run_id="r_amend") if e.type is EventType.RUN_RESUMED]
    finally:
        app.close()


# --------------------------------------------------------------------------- #
# RVW-24 / RVW-25 大整数在规范化里折成浮点
# --------------------------------------------------------------------------- #


def test_digests_of_large_distinct_integers_differ() -> None:
    first = digest_of({"amount": 9007199254740992})
    second = digest_of({"amount": 9007199254740993})

    assert first != second, "两个不同的大整数金额得到了同一个摘要"


def test_approval_payload_binding_distinguishes_large_integers() -> None:
    from jagent.app.runner import _payload_hash

    approved = Step(
        id="s1",
        tool="transfer",
        args={"to_id": 9223372036854775807, "amount": 9007199254740993},
    )
    executed = Step(
        id="s1",
        tool="transfer",
        args={"to_id": 9223372036854775806, "amount": 9007199254740992},
    )

    assert _payload_hash(approved) != _payload_hash(executed), (
        "两个不同的收款人/金额共享同一 payload_hash，stale-approval 守卫会放行未批准的参数"
    )


# --------------------------------------------------------------------------- #
# RVW-26 / RVW-27 数字接地把事实包里的杂项数字当作事实
# --------------------------------------------------------------------------- #


# --------------------------------------------------------------------------- #
# RVW-28 墙钟预算不跨 drive 累计
# --------------------------------------------------------------------------- #


def test_wall_clock_budget_accumulates_across_drives(harness, monkeypatch) -> None:
    import jagent.app.runner as runner_module

    from .test_review_session import _runner

    start_run(harness.writer, "r_wall")
    harness.writer.budget("r_wall", "wall_s", delta=1000.0)
    assert harness.world.runs["r_wall"].budget["wall_s"] >= 1000.0

    monkeypatch.setattr(runner_module, "time", SimpleNamespace(time=lambda: 0.0))

    outcome = _runner(harness).drive("r_wall")

    assert outcome.reason == "wall_clock_exceeded", (
        "已累计 1000s 墙钟预算，新一次 drive 却当作 0，没有按 run 总时长拦截"
    )


# --------------------------------------------------------------------------- #
# RVW-29 approved 集合没有对账日志
# --------------------------------------------------------------------------- #


def test_approved_alone_cannot_clear_an_in_doubt_step() -> None:
    from jagent.contracts import Plan, Step
    from jagent.harness.fold import RunState, StepState

    run = RunState(run_id="r_doubt", kind="execute")
    run.plan = Plan(steps=(Step(id="s1", tool="shell.exec"),))
    run.steps["s1"] = StepState(id="s1", status="running", started_seq=5, finished_seq=0)

    asked = reconcile_in_doubt(run, approved=frozenset({"s1"}))

    assert "s1" in asked, "日志里没有任何 approval.received，仅凭调用方传的 approved 就把悬案当已批准重跑"
