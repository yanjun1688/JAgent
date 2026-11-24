"""跨会话入口路由（A1′）：decide/cancel/查询必须落在 run 的 owner 会话上。

背景：API 的 decide/cancel/get_run 过去一律读 ``app.session``（默认 s_main），
而每个会话有自己的 Runner / Writer。结果 running 态的取消 marker 写进默认 Runner，
owner Runner 永远看不到——用户点了取消，run 却继续跑完，且日志里没有任何取消事实。
"""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from jagent.api import create_app
from jagent.contracts import EventType, Plan, Question, payload_run_id, plan_to_dict
from jagent.harness.human import HumanCenter
from jagent.wiring import Writer, build_app


def _foreign_run(app, owner: str, run_id: str) -> Writer:
    writer = Writer(app.store, app.world, owner)
    # 空计划：无工具副作用，drive 要么被取消 marker 截住，要么直接走到 completed。
    plan = Plan(steps=())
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
    return writer


def test_cancel_of_foreign_running_run_actually_takes_effect(tmp_path: Path) -> None:
    """running 态跨会话取消：marker 必须落到 owner Runner，边界真的落 RUN_CANCELLED。"""

    app = build_app(tmp_path)
    try:
        owner = app.create_session()
        run_id = "run-foreign-running"
        _foreign_run(app, owner, run_id)
        assert app.world.runs[run_id].status == "running"

        api = create_app(root=tmp_path, app=app)
        with TestClient(api) as client:
            response = client.post(f"/runs/{run_id}/cancel", json={"reason": "changed mind"})
            assert response.status_code == 200

        outcome = app.session_for(owner).runner.drive(run_id)
        assert outcome.status == "cancelled"

        events = app.store.read()
        cancelled = [e for e in events if e.type is EventType.RUN_CANCELLED and payload_run_id(e) == run_id]
        assert cancelled, "取消 marker 没落到 owner Runner，run 被继续跑到终态"
        assert cancelled[-1].session_id == owner
        assert not [e for e in events if e.type is EventType.RUN_COMPLETED and payload_run_id(e) == run_id]
    finally:
        app.close()


def test_decision_of_foreign_run_is_stamped_with_owner(tmp_path: Path) -> None:
    """跨会话审批：APPROVAL_RESOLVED 必须盖 owner 的 session_id。"""

    app = build_app(tmp_path)
    try:
        owner = app.create_session()
        run_id = "run-foreign-approval"
        writer = _foreign_run(app, owner, run_id)
        HumanCenter(writer).request(run_id, "s1", "hash")

        api = create_app(root=tmp_path, app=app)
        with TestClient(api) as client:
            response = client.post(f"/runs/{run_id}/decision", json={"decision": "approve"})
            assert response.status_code == 200

        resolved = [
            e for e in app.store.read() if e.type is EventType.APPROVAL_RESOLVED and payload_run_id(e) == run_id
        ]
        assert resolved
        assert resolved[-1].session_id == owner
    finally:
        app.close()


def test_get_run_uses_owner_pending_question(tmp_path: Path) -> None:
    """GET /runs/{id} 的当前问题必须来自 owner 会话，不是默认会话。"""

    app = build_app(tmp_path)
    try:
        owner = app.create_session()
        run_id = "run-foreign-question"
        writer = _foreign_run(app, owner, run_id)
        assert app.world.runs[run_id].status == "running"
        writer.emit(EventType.RUN_SUSPENDED, {"at_step": "s1"}, run_id=run_id)
        assert app.world.runs[run_id].status == "waiting_human"
        question = Question(slot="choice", text="选 A 还是 B？", options=("A", "B"))
        app.session_for(owner)._pending = question

        api = create_app(root=tmp_path, app=app)
        with TestClient(api) as client:
            response = client.get(f"/runs/{run_id}")
            assert response.status_code == 200
            payload = response.json()
            assert payload["question"] is not None
            assert payload["question"]["slot"] == "choice"
    finally:
        app.close()
