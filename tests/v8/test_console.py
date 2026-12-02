"""运行台视图：环计数、步骤行、审批态、终态与空态。

BDD：Given 一条 run 投影与它所属 turn 的事件，When 组装运行台视图，
Then 所有计数与状态都可由输入复算，前端不需要二次判断。
"""

from __future__ import annotations

from typing import Any

from jagent.console import console_view, step_rows
from jagent.contracts import (
    Event,
    EventType,
    Plan,
    Result,
    RunStatus,
    RunVerdict,
    Step,
    StepStatus,
    VerificationKind,
)
from jagent.harness.fold import RunState, StepState

RUN = "r1"


def _ev(seq: int, kind: EventType, payload: dict[str, Any], session: str = "s1") -> Event:
    return Event(
        event_id=f"e{seq}",
        seq=seq,
        type=kind,
        payload=payload,
        session_id=session,
        step_id=None,
        at=100.0 + seq * 0.1,
    )


def _turn(*, completed: bool = True) -> list[Event]:
    events = [
        _ev(1, EventType.TURN_RECEIVED, {"text": "跑一遍下单主链路", "text_hash": "h"}),
        _ev(2, EventType.RUN_STARTED, {"run_id": RUN, "kind": "execute"}),
        _ev(3, EventType.PLAN_FROZEN, {"run_id": RUN, "plan": {"steps": [{"id": "s1"}, {"id": "s2"}]}, "version": 1}),
        _ev(4, EventType.STEP_STARTED, {"run_id": RUN, "step_id": "s1", "attempt": 1}),
        _ev(5, EventType.STEP_FINISHED, {"run_id": RUN, "step_id": "s1", "status": "ok"}),
        _ev(6, EventType.STEP_VERIFIED, {"run_id": RUN, "step_id": "s1", "result": "pass"}),
    ]
    if completed:
        events += [
            _ev(7, EventType.RUN_COMPLETED, {"run_id": RUN, "result": {"summary": "主链路通过"}}),
            _ev(8, EventType.TURN_ENDED, {"outcome": "answered"}),
        ]
    return events


def _run(steps: tuple[Step, ...], states: dict[str, StepState], **overrides: Any) -> RunState:
    run = RunState(run_id=RUN, kind="execute")
    run.plan = Plan(steps=steps)
    run.steps = states
    for key, value in overrides.items():
        setattr(run, key, value)
    return run


def test_console_view_counts_the_loop_from_the_turn_window() -> None:
    run = _run(
        (
            Step(id="s1", tool="fs.read", args={"path": "a.txt"}),
            Step(id="s2", tool="fs.write", args={"path": "b.txt"}),
        ),
        {
            "s1": StepState(id="s1", status=StepStatus.PASSED, verification=VerificationKind.CONTRACT.value),
            "s2": StepState(id="s2", status=StepStatus.PENDING),
        },
    )
    view = console_view(_turn(), run)
    loop = view["loop"]
    assert view["goal"] == "跑一遍下单主链路"
    assert loop["events"] == 8
    assert loop["settled"] == 1
    assert loop["total"] == 2
    assert loop["debt"] == 1
    assert loop["round"] == 1
    assert [phase["count"] for phase in loop["phases"]] == [1, 1, 3, 1, 2]
    assert [phase["active"] for phase in loop["phases"]] == [False, False, False, False, True]
    assert loop["duration_s"] == 0.6


def test_step_rows_show_tool_primary_arg_and_verification() -> None:
    run = _run(
        (
            Step(id="s1", tool="http.read", args={"method": "GET", "path": "/orders"}, gated=False),
            Step(id="s2", tool="shell.exec", args={"command": "pytest -q"}, gated=True),
        ),
        {
            "s1": StepState(id="s1", status=StepStatus.PASSED, verification=VerificationKind.CONTRACT.value),
            "s2": StepState(
                id="s2",
                status=StepStatus.PASSED,
                verification=VerificationKind.EXECUTION_ONLY.value,
                approved_hash="h",
            ),
        },
    )
    rows = step_rows(run)
    assert rows[0]["arg"] == "GET /orders"
    assert rows[0]["verification"] == "contract"
    assert rows[0]["approval"] == "not_required"
    assert rows[1]["arg"] == "pytest -q"
    assert rows[1]["approval"] == "approved"


def test_step_rows_cover_pending_and_rejected_approval() -> None:
    run = _run(
        (
            Step(id="s1", tool="shell.exec", args={"command": "rm -rf x"}, gated=True),
            Step(id="s2", tool="shell.exec", args={"command": "deploy"}, gated=True),
        ),
        {
            "s1": StepState(id="s1", status=StepStatus.PENDING),
            "s2": StepState(id="s2", status=StepStatus.FAILED, rejected_by_human=True),
        },
        approval={"step_id": "s1"},
    )
    rows = step_rows(run)
    assert rows[0]["approval"] == "pending"
    assert rows[1]["approval"] == "rejected"


def test_console_view_counts_a_pending_approval_as_debt() -> None:
    run = _run(
        (Step(id="s1", tool="shell.exec", args={"command": "deploy"}, gated=True),),
        {"s1": StepState(id="s1", status=StepStatus.PENDING)},
        status=RunStatus.WAITING_HUMAN,
        approval={"step_id": "s1"},
    )
    view = console_view(_turn(completed=False), run)
    assert view["loop"]["debt"] == 2  # 未结算 1 + 待确认 1
    assert view["loop"]["status"] == "waiting_human"


def test_console_view_exposes_terminal_summary() -> None:
    run = _run(
        (Step(id="s1", tool="fs.read", args={"path": "a.txt"}),),
        {"s1": StepState(id="s1", status=StepStatus.PASSED)},
        status=RunStatus.COMPLETED,
        result=Result(run_id=RUN, verdict=RunVerdict.COMPLETED, summary="主链路通过"),
    )
    view = console_view(_turn(), run)
    assert view["terminal"] == {"status": "completed", "summary": "主链路通过", "verdict": "completed"}


def test_console_view_falls_back_to_run_steps_without_plan() -> None:
    run = RunState(run_id=RUN, kind="execute")
    run.steps = {"s1": StepState(id="s1", status=StepStatus.RUNNING, started_seq=1)}
    view = console_view(_turn(completed=False), run)
    assert view["steps"][0]["id"] == "s1"
    assert view["steps"][0]["tool"] == ""
    assert view["loop"]["total"] == 1


def test_console_view_is_empty_before_any_event() -> None:
    run = RunState(run_id=RUN, kind="execute")
    view = console_view([], run)
    assert view["empty"] is True
    assert view["goal"] == ""
    assert view["loop"]["events"] == 0
    assert view["flow"]["folded"] == 0


def test_step_rows_accept_fold_string_status() -> None:
    """fold 把状态转移值原样存成字符串（`step.status = to`），投影必须两种都吃。"""

    run = _run(
        (Step(id="s1", tool="fs.read", args={"path": "a.txt"}),),
        {"s1": StepState(id="s1", status="passed")},  # type: ignore[arg-type]
    )
    rows = step_rows(run)
    assert rows[0]["status"] == "passed"


def test_activity_marks_the_components_the_flow_touched() -> None:
    run = _run(
        (Step(id="s1", tool="fs.read", args={"path": "a.txt"}),),
        {"s1": StepState(id="s1", status=StepStatus.PASSED)},
    )
    view = console_view(_turn(), run)
    activity = view["activity"]
    assert activity["executor"]["seq"] == 5
    assert activity["verifier"]["seq"] == 6
    assert view["unmapped_components"] == []
