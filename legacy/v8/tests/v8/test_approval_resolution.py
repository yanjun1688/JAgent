"""审批解析四态与用户输入上限。"""

from __future__ import annotations

from pathlib import Path

import pytest

from jagent.contracts import (
    ApprovalResolution,
    Budget,
    EventType,
    Plan,
    RunStateError,
    RunStatus,
    Step,
    plan_to_dict,
)
from jagent.config import load_config
from jagent.wiring import BuildOptions, build_app

SESSION = "s_main"


def _seed_run(app, run_id: str, *, ttl_s: float | None = None) -> str:
    plan = Plan(steps=())
    app.writer.emit(
        EventType.RUN_STARTED,
        {"run_id": run_id, "kind": "execute", "env": {"git_commit": "t", "config_hash": "t"}},
        run_id=run_id,
    )
    app.writer.emit(
        EventType.PLAN_FROZEN,
        {"plan": plan_to_dict(plan), "plan_hash": "frozen", "version": 1},
        run_id=run_id,
    )
    return app.human.request(run_id, "s1", "hash", ttl_s=ttl_s)


def test_resolve_detail_distinguishes_applied_duplicate_and_expired(tmp_path: Path) -> None:
    app = build_app(tmp_path)
    token = _seed_run(app, "r_states")
    assert app.human.resolve_detail("r_states", token, "approve") is ApprovalResolution.APPLIED
    assert app.human.resolve_detail("r_states", token, "approve") is ApprovalResolution.DUPLICATE

    resolved = [e for e in app.store.read(run_id="r_states") if e.type is EventType.APPROVAL_RESOLVED]
    assert resolved and all(e.payload.get("step_id") == "s1" for e in resolved)

    expired = _seed_run(app, "r_expired", ttl_s=-1)
    assert app.human.resolve_detail("r_expired", expired, "approve") is ApprovalResolution.EXPIRED
    expired_resolved = [e for e in app.store.read(run_id="r_expired") if e.type is EventType.APPROVAL_RESOLVED]
    assert expired_resolved and expired_resolved[-1].payload.get("step_id") == "s1"
    app.close()


def test_gated_step_is_not_auto_approved(tmp_path: Path) -> None:
    """gated 是步骤级硬闸门：auto_approve_tools 不能覆盖它。"""
    app = build_app(
        tmp_path,
        options=BuildOptions(budget=Budget(auto_approve_tools=("shell.exec",))),
    )
    plan = Plan(steps=(Step(id="s1", tool="shell.exec", args={"cmd": "echo hi"}, gated=True),))
    try:
        outcome = app.runner.start_and_run(plan)
        assert outcome.status is RunStatus.WAITING_HUMAN
    finally:
        app.close()


def test_duplicate_resume_is_rejected_instead_of_waiting(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    app = build_app(tmp_path)
    _seed_run(app, "r_duplicate")
    monkeypatch.setattr(app.human, "resolve_detail", lambda *args, **kwargs: ApprovalResolution.DUPLICATE)

    with pytest.raises(RunStateError):
        app.session.resume_run("r_duplicate", "approve")
    app.close()


def test_expired_resume_cancels_the_run_and_clears_approval(tmp_path: Path) -> None:
    app = build_app(tmp_path)
    _seed_run(app, "r_expired_resume", ttl_s=-1)

    outcome = app.session.resume_run("r_expired_resume", "approve")

    run = app.world.runs["r_expired_resume"]
    assert outcome.status == "answered"
    assert run.status.value == "cancelled"
    assert run.approval is None
    assert [e for e in app.store.read(run_id="r_expired_resume") if e.type is EventType.RUN_CANCELLED]
    app.close()


def test_user_input_chars_is_a_configured_knob() -> None:
    assert load_config().budget.user_input_chars == 2000


def test_user_inputs_are_bounded_before_they_reach_the_ledger(tmp_path: Path) -> None:
    app = build_app(tmp_path)
    app.writer.emit(
        EventType.CLARIFY_ASKED,
        {"round": 1, "kind": "slots", "questions": [{"slot": "x", "text": "?"}]},
    )
    app.session.handle_turn("hi", {"x": "A" * 5000})

    slots = [e for e in app.store.read() if e.type is EventType.SLOT_UPDATED]
    assert slots and len(slots[-1].payload["value"]) == 2000

    _seed_run(app, "r_comment")
    app.session.resume_run("r_comment", "approve", comment="B" * 5000)
    approvals = [e for e in app.store.read(run_id="r_comment") if e.type is EventType.APPROVAL_RECEIVED]
    assert approvals and len(approvals[-1].payload["comment"]) == 2000

    _seed_run(app, "r_reason")
    app.session.cancel_run("r_reason", reason="C" * 5000)
    cancellations = [e for e in app.store.read(run_id="r_reason") if e.type is EventType.RUN_CANCELLED]
    assert cancellations and len(cancellations[-1].payload["reason"]) == 2000
    app.close()
