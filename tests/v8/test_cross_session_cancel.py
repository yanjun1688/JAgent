"""B03 · 跨会话取消：run 归谁，取消事件/通知/上下文清理就都归谁。

RVW-15 只修了 RUN_CANCELLED 的 session_id；reply 通知与 pending 上下文仍用
「正在发言的会话」。TTL reaper 扫全局 run，因此任何会话的 turn 都可能替别人
取消 run，把通知贴错房间。此文件钉住入口级 owner 委托。
"""

from __future__ import annotations

from pathlib import Path

from jagent.contracts import EventType, IntentDecision, IntentType, Plan, RunStateError, plan_to_dict
from jagent.harness.writer import Writer
from jagent.wiring import build_app


def _start_run(writer: Writer, run_id: str, *, then=None) -> None:
    writer.emit(
        EventType.RUN_STARTED,
        {"run_id": run_id, "kind": "execute", "env": {"git_commit": "t", "config_hash": "t"}},
        run_id=run_id,
    )
    writer.emit(
        EventType.PLAN_FROZEN,
        {
            "plan": plan_to_dict(Plan(steps=(), then=then, version=1)),
            "plan_hash": "frozen",
            "version": 1,
        },
        run_id=run_id,
    )


def _decision() -> IntentDecision:
    return IntentDecision(type=IntentType.EXECUTE, confidence=0.9)


def test_ttl_reap_routes_notice_and_pending_to_the_owner(tmp_path: Path) -> None:
    """Given sB 的审批过期，When s_main 的 turn 触发 reaper，
    Then 取消事件与 reply 通知都盖 sB，历史只进 sB，pending 只在 sB 清理。"""

    app = build_app(tmp_path / "app")
    try:
        owner = app.create_session()
        owner_session = app.session_for(owner)
        owner_writer = Writer(app.store, app.world, owner)
        _start_run(owner_writer, "r_foreign")
        owner_writer.emit(
            EventType.APPROVAL_REQUESTED,
            {
                "step_id": "s1",
                "token": "tok",
                "payload_hash": "hash",
                "expires_at": 1.0,
                "context": "x",
            },
            run_id="r_foreign",
        )
        owner_session._pending_turns["r_foreign"] = (_decision(), "原话")

        app.session.handle_turn("你好")

        cancelled = [
            e
            for e in app.store.read()
            if e.type is EventType.RUN_CANCELLED and e.run_id == "r_foreign"
        ]
        notices = [
            e
            for e in app.store.read()
            if e.type is EventType.ADVICE_DELIVERED and e.payload.get("mode") == "reply"
        ]
        assert len(cancelled) == 1 and cancelled[0].session_id == owner
        assert len(notices) == 1 and notices[0].session_id == owner
        assert any("已取消" in item["text"] for item in app.world.session(owner).history)
        assert not any("已取消" in item["text"] for item in app.world.session("s_main").history)
        assert "r_foreign" not in owner_session._pending_turns
        assert "r_foreign" not in app.session._pending_turns
    finally:
        app.close()


def test_cross_session_cooperative_cancel_uses_the_owner_runner(tmp_path: Path) -> None:
    """Given run 归 sB 且在 running，When s_main 取消它，
    Then sB 的 Runner 消费标记后落 run.cancelled（通知由驱动 turn 的 Session 发）。"""

    app = build_app(tmp_path / "app")
    try:
        owner = app.create_session()
        owner_session = app.session_for(owner)
        owner_writer = Writer(app.store, app.world, owner)
        _start_run(owner_writer, "r_running")

        app.session.cancel_run("r_running")
        assert app.world.runs["r_running"].status == "running", "协作取消只设标记，不在入口落终态"

        outcome = owner_session.runner.drive("r_running")
        assert outcome.status == "cancelled"
        assert app.world.runs["r_running"].status == "cancelled"

        cancelled = [
            e for e in app.store.read() if e.type is EventType.RUN_CANCELLED and e.run_id == "r_running"
        ]
        assert len(cancelled) == 1 and cancelled[0].session_id == owner
    finally:
        app.close()


def test_double_reap_emits_exactly_one_terminal_and_one_notice(tmp_path: Path) -> None:
    app = build_app(tmp_path / "app")
    try:
        owner = app.create_session()
        owner_writer = Writer(app.store, app.world, owner)
        _start_run(owner_writer, "r_twice")
        owner_writer.emit(
            EventType.APPROVAL_REQUESTED,
            {"step_id": "s1", "token": "tok", "payload_hash": "hash", "expires_at": 1.0, "context": "x"},
            run_id="r_twice",
        )

        app.session.handle_turn("第一次")
        app.session.handle_turn("第二次")

        assert len([e for e in app.store.read() if e.type is EventType.RUN_CANCELLED]) == 1
        assert len([e for e in app.store.read() if e.type is EventType.ADVICE_DELIVERED]) == 1
    finally:
        app.close()


def test_reaper_survives_a_run_finished_between_scan_and_cancel(tmp_path: Path, monkeypatch) -> None:
    """扫描到过期 run 后它被别人决定掉：不能让无关用户的 turn 抛异常。"""

    app = build_app(tmp_path / "app")
    try:
        owner = app.create_session()
        owner_writer = Writer(app.store, app.world, owner)
        _start_run(owner_writer, "r_race")
        owner_writer.emit(
            EventType.APPROVAL_REQUESTED,
            {"step_id": "s1", "token": "tok", "payload_hash": "hash", "expires_at": 1.0, "context": "x"},
            run_id="r_race",
        )
        def decided_elsewhere(run_id, reason="user cancelled"):
            raise RunStateError(f"run {run_id} was decided elsewhere")

        monkeypatch.setattr(app.session, "cancel_run", decided_elsewhere)

        outcome = app.session.handle_turn("你好")

        assert outcome.status in ("answered", "needs_input")
    finally:
        app.close()
