"""会话消息投影：用户原话 + 助手回复（含追问/事实块），按 seq 排序。"""

from __future__ import annotations

from typing import Any

from jagent.contracts import Event, EventType
from jagent.conversation import session_messages


def _ev(seq: int, kind: EventType, payload: dict[str, Any], session: str = "s1") -> Event:
    return Event(
        event_id=f"e{seq}",
        seq=seq,
        type=kind,
        payload=payload,
        session_id=session,
        step_id=None,
        at=100.0 + seq,
    )


def test_messages_keep_user_assistant_order() -> None:
    events = [
        _ev(1, EventType.TURN_RECEIVED, {"text": "跑一遍下单主链路"}),
        _ev(
            2,
            EventType.ADVICE_DELIVERED,
            {"delivery": {"interpretation": "主链路通过。", "facts": "步骤 1/1 通过"}},
        ),
        _ev(3, EventType.TURN_RECEIVED, {"text": "再看一眼"}),
    ]
    messages = session_messages(events, "s1")
    assert [message["role"] for message in messages] == ["user", "agent", "user"]
    assert messages[1]["text"] == "主链路通过。"
    assert messages[1]["facts"] == "步骤 1/1 通过"


def test_clarify_question_is_an_assistant_message() -> None:
    events = [
        _ev(1, EventType.TURN_RECEIVED, {"text": "测一下支付"}),
        _ev(
            2,
            EventType.CLARIFY_ASKED,
            {"round": 1, "kind": "slot", "questions": [{"slot": "env", "text": "支付走哪个环境？"}]},
        ),
    ]
    messages = session_messages(events, "s1")
    assert messages[-1]["role"] == "agent"
    assert messages[-1]["text"] == "支付走哪个环境？"


def test_other_sessions_and_empty_delivery_are_skipped() -> None:
    events = [
        _ev(1, EventType.TURN_RECEIVED, {"text": "本会话"}, session="s1"),
        _ev(2, EventType.TURN_RECEIVED, {"text": "别的会话"}, session="s2"),
        _ev(3, EventType.ADVICE_DELIVERED, {"delivery": {}}, session="s1"),
    ]
    messages = session_messages(events, "s1")
    assert [message["text"] for message in messages] == ["本会话"]


def test_limit_keeps_the_latest_messages() -> None:
    events = [_ev(index, EventType.TURN_RECEIVED, {"text": f"第{index}句"}) for index in range(1, 6)]
    messages = session_messages(events, "s1", limit=2)
    assert [message["text"] for message in messages] == ["第4句", "第5句"]
