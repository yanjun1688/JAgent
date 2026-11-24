"""run → owner session 的唯一解析（跨会话入口路由）。

`decide` / `cancel` / 查询当前问题这类入口拿到的是 run_id，而不是 session_id；
每个会话有自己的 Runner/Writer，走默认会话会把 marker 写进错的 Runner。
所有权只从事件事实推导：首条 RUN_STARTED 的 session_id 就是 run 的 owner。
"""

from __future__ import annotations

from collections.abc import Iterable

from ..contracts import Event, EventType, payload_run_id


def owner_session_id(events: Iterable[Event], run_id: str) -> str | None:
    """从事件流里找 run 的归属会话；找不到返回 None（调用方回落到默认会话）。"""

    for event in events:
        if event.type is EventType.RUN_STARTED and payload_run_id(event) == run_id and event.session_id:
            return event.session_id
    return None
