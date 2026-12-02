"""会话消息投影：把事件流折成"用户说了什么 / 助手回了什么"。

对话页是主视图，刷新或切任务时必须能看到历史；而消息的真相本来就在
append-only 事件流里（`turn.received.text` / `advice.delivered.delivery` /
`clarify.asked.questions`）。这里只做只读投影，不写事件、不调模型。

口径：
- user  = turn.received.text（用户原话）
- agent = advice.delivered.delivery.interpretation（+ facts 单独给）
        或 clarify.asked 的问题文本（追问也是助手说的话）
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from .contracts import Event, EventType


def _text(value: Any) -> str:
    return value.strip() if isinstance(value, str) else ""


def _clarify_text(payload: dict[str, Any]) -> str:
    questions = payload.get("questions")
    if not isinstance(questions, list):
        return ""
    lines = []
    for question in questions:
        if isinstance(question, dict):
            text = _text(question.get("text"))
            if text:
                lines.append(text)
    return "\n".join(lines)


def session_messages(events: Iterable[Event], session_id: str, limit: int = 200) -> list[dict[str, Any]]:
    """一次会话的消息（seq 升序，最多 ``limit`` 条，取最近一段）。"""

    messages: list[dict[str, Any]] = []
    for event in sorted(events, key=lambda item: item.seq):
        if event.session_id != session_id:
            continue
        payload = event.payload
        if event.type is EventType.TURN_RECEIVED:
            text = _text(payload.get("text"))
            if text:
                messages.append({"role": "user", "text": text, "facts": "", "at": event.at, "seq": event.seq})
        elif event.type is EventType.ADVICE_DELIVERED:
            delivery = payload.get("delivery")
            delivery = delivery if isinstance(delivery, dict) else {}
            interpretation = _text(delivery.get("interpretation"))
            facts = _text(delivery.get("facts"))
            if not interpretation and not facts:
                continue
            messages.append(
                {
                    "role": "agent",
                    "text": interpretation or "本次只有事实块，模型没有给出解读。",
                    "facts": facts,
                    "at": event.at,
                    "seq": event.seq,
                }
            )
        elif event.type is EventType.CLARIFY_ASKED:
            text = _clarify_text(payload)
            if text:
                messages.append({"role": "agent", "text": text, "facts": "", "at": event.at, "seq": event.seq})
    return messages[-limit:]


__all__ = ["session_messages"]
