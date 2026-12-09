"""运行台投影：路由全覆盖、turn 窗口、流表派生量。

BDD：Given 一条真实的 turn 事件序列，When 投影成运行台行，Then 路由/相位/
间隔都是事件自己说的事实，且 35 个事件类型一个不漏。
"""

from __future__ import annotations

from typing import Any

from jagent.contracts import Event, EventType
from jagent.flow import (
    COMPONENTS,
    PHASES,
    ROUTES,
    component_ids,
    flow_rows,
    goal_of,
    route_of,
    topology,
    turn_window,
)


def _ev(seq: int, kind: EventType, payload: dict[str, Any], session: str = "s1", at: float | None = None) -> Event:
    return Event(
        event_id=f"e{seq}",
        seq=seq,
        type=kind,
        payload=payload,
        session_id=session,
        step_id=None,
        at=100.0 + seq * 0.1 if at is None else at,
    )


def _turn_events(run_id: str = "r1", session: str = "s1") -> list[Event]:
    return [
        _ev(1, EventType.TURN_RECEIVED, {"text_hash": "h", "text": "跑一遍下单主链路"}, session),
        _ev(2, EventType.INTENT_ROUTED, {"type": "execute", "confidence": 0.9, "missing_params": []}, session),
        _ev(3, EventType.PLAN_PROPOSED, {"plan": {"steps": []}, "plan_hash": "p1", "attempt": 1}, session),
        _ev(4, EventType.RUN_STARTED, {"run_id": run_id, "kind": "execute", "env": {}}, session),
        _ev(5, EventType.PLAN_FROZEN, {"run_id": run_id, "plan": {"steps": [{"id": "s1"}]}, "version": 1}, session),
        _ev(6, EventType.STEP_STARTED, {"run_id": run_id, "step_id": "s1", "attempt": 1}, session),
        _ev(7, EventType.STEP_FINISHED, {"run_id": run_id, "step_id": "s1", "status": "ok"}, session),
        _ev(8, EventType.STEP_VERIFIED, {"run_id": run_id, "step_id": "s1", "result": "pass"}, session),
        _ev(9, EventType.RUN_COMPLETED, {"run_id": run_id, "result": {"summary": "主链路通过"}}, session),
        _ev(10, EventType.ADVICE_DELIVERED, {"delivery": {"interpretation": "看起来正常"}}, session),
        _ev(11, EventType.TURN_ENDED, {"outcome": "answered"}, session),
        _ev(12, EventType.TURN_RECEIVED, {"text_hash": "h2", "text": "下一轮"}, session),
    ]


def test_every_event_type_has_a_route() -> None:
    assert set(ROUTES) == set(EventType)


def test_routes_reference_known_components() -> None:
    unknown = {
        (kind.value, endpoint)
        for kind, route in ROUTES.items()
        for endpoint in (route.src, route.dst)
        if endpoint not in component_ids
    }
    assert unknown == set()


def test_routes_use_known_phases() -> None:
    assert {route.phase for route in ROUTES.values()} <= set(PHASES)


def test_topology_lists_groups_components_phases_and_invariants() -> None:
    view = topology()
    assert [group["id"] for group in view["groups"]] == ["entry", "loop", "base", "external"]
    assert len(view["components"]) == len(COMPONENTS)
    assert [phase["id"] for phase in view["phases"]] == list(PHASES)
    assert len(view["invariants"]) == 3
    assert {item["layer"] for item in view["components"]} == {"core", "impl", "external"}
    assert all(item["short"] for item in view["components"])


def test_turn_window_starts_at_turn_received_and_stops_before_next_turn() -> None:
    events = _turn_events()
    window = turn_window(events, "r1")
    assert [event.seq for event in window] == list(range(1, 12))
    assert goal_of(window) == "跑一遍下单主链路"


def test_turn_window_includes_resume_after_handoff() -> None:
    events = [
        _ev(1, EventType.TURN_RECEIVED, {"text": "跑一遍"}),
        _ev(2, EventType.RUN_STARTED, {"run_id": "r1", "kind": "execute"}),
        _ev(3, EventType.STEP_STARTED, {"run_id": "r1", "step_id": "s1"}),
        _ev(4, EventType.STEP_FINISHED, {"run_id": "r1", "step_id": "s1", "status": "ok"}),
        _ev(5, EventType.APPROVAL_REQUESTED, {"run_id": "r1", "step_id": "s2"}),
        _ev(6, EventType.RUN_SUSPENDED, {"run_id": "r1", "at_step": "s2"}),
        _ev(7, EventType.TURN_ENDED, {"outcome": "handed_off"}),
        _ev(8, EventType.APPROVAL_RECEIVED, {"run_id": "r1", "decision": "approve"}),
        _ev(9, EventType.APPROVAL_RESOLVED, {"run_id": "r1", "applied": True}),
        _ev(10, EventType.RUN_RESUMED, {"run_id": "r1"}),
        _ev(11, EventType.STEP_STARTED, {"run_id": "r1", "step_id": "s2"}),
        _ev(12, EventType.STEP_FINISHED, {"run_id": "r1", "step_id": "s2", "status": "ok"}),
        _ev(13, EventType.RUN_COMPLETED, {"run_id": "r1", "result": {"summary": "ok"}}),
        _ev(14, EventType.TURN_ENDED, {"outcome": "answered"}),
    ]
    assert [event.seq for event in turn_window(events, "r1")] == list(range(1, 15))


def test_turn_window_falls_back_to_run_events_without_turn() -> None:
    events = [
        _ev(1, EventType.RUN_STARTED, {"run_id": "r1", "kind": "execute"}),
        _ev(2, EventType.STEP_STARTED, {"run_id": "r1", "step_id": "s1"}),
        _ev(3, EventType.RUN_COMPLETED, {"run_id": "r1", "result": {"summary": "ok"}}),
    ]
    assert [event.seq for event in turn_window(events, "r1")] == [1, 2, 3]
    assert goal_of(turn_window(events, "r1")) == ""


def test_turn_window_is_empty_for_unknown_run() -> None:
    assert turn_window(_turn_events(), "run_missing") == []


def test_turn_window_ignores_other_sessions() -> None:
    events = [
        _ev(1, EventType.TURN_RECEIVED, {"text": "跑一遍下单主链路"}),
        _ev(2, EventType.TURN_RECEIVED, {"text": "别的会话"}, session="s2"),
        _ev(3, EventType.RUN_STARTED, {"run_id": "r1", "kind": "execute"}),
        _ev(4, EventType.TURN_ENDED, {"outcome": "answered"}),
    ]
    window = turn_window(events, "r1")
    assert [event.seq for event in window] == [1, 3, 4]
    assert all(event.session_id == "s1" for event in window)
    assert goal_of(window) == "跑一遍下单主链路"


def test_flow_rows_carry_route_phase_delta_and_bytes() -> None:
    rows = flow_rows(_turn_events())
    assert rows[0]["seq"] == 1
    assert rows[0]["delta_ms"] is None
    assert rows[1]["delta_ms"] == 100
    assert all(row["bytes"] > 0 for row in rows)
    assert {row["phase"] for row in rows} <= set(PHASES)
    assert rows[0]["src"] == "user" and rows[0]["dst"] == "session"


def test_flow_rows_mark_noise_as_non_key() -> None:
    events = [
        _ev(1, EventType.STEP_STATE_CHANGED, {"run_id": "r1", "step_id": "s1", "from": "pending", "to": "running"}),
        _ev(2, EventType.BUDGET_CONSUMED, {"run_id": "r1", "kind": "steps", "delta": 1, "total": 1}),
        _ev(3, EventType.STEP_STARTED, {"run_id": "r1", "step_id": "s1"}),
    ]
    by_type = {row["type"]: row for row in flow_rows(events)}
    assert by_type["step.state_changed"]["key"] is False
    assert by_type["budget.consumed"]["key"] is False
    assert by_type["step.started"]["key"] is True


def test_failed_step_and_failed_verify_are_bad_toned() -> None:
    events = [
        _ev(1, EventType.STEP_FINISHED, {"run_id": "r1", "step_id": "s1", "status": "error"}),
        _ev(2, EventType.STEP_VERIFIED, {"run_id": "r1", "step_id": "s1", "result": "fail"}),
    ]
    assert [row["tone"] for row in flow_rows(events)] == ["bad", "bad"]


def test_model_called_is_routed_to_its_caller() -> None:
    planner = _ev(1, EventType.MODEL_CALLED, {"run_id": "r1", "purpose": "planner"})
    router = _ev(2, EventType.MODEL_CALLED, {"run_id": "r1", "purpose": "router"})
    assert (route_of(planner).src, route_of(planner).phase) == ("planner", "plan")
    assert (route_of(router).src, route_of(router).phase) == ("router", "intake")
