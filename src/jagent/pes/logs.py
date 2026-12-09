"""日志环形缓冲 + SSE 数据源。

前端日志页要两样东西：`GET /api/logs?after=N` 取历史，`GET /api/logs/stream` 收实时。
日志是运行观测，**不是事件**：这里不碰事件库，只挂在 `logging` 上。
"""

from __future__ import annotations

import logging
import threading
import time
from collections import deque
from typing import Any

#: 环形缓冲容量：够翻一屏历史即可，不做持久化。
CAPACITY = 800


class LogBuffer(logging.Handler):
    """把日志记录收进定长环形缓冲，并给出自增 id 供前端游标。"""

    def __init__(self, capacity: int = CAPACITY) -> None:
        super().__init__()
        self._items: deque[dict[str, Any]] = deque(maxlen=capacity)
        self._lock = threading.Lock()
        self._next_id = 0
        self._cond = threading.Condition(self._lock)

    # ---------------------------------------------------------------- handler --
    def emit(self, record: logging.LogRecord) -> None:
        try:
            message = record.getMessage()
        except Exception:  # pragma: no cover - 格式化失败不该拖垮日志
            message = str(record.msg)
        with self._cond:
            self._items.append(
                {
                    "id": self._next_id,
                    "at": record.created,
                    "level": record.levelname,
                    "logger": record.name,
                    "message": message,
                }
            )
            self._next_id += 1
            self._cond.notify_all()

    # ------------------------------------------------------------------- read --
    def since(self, after: int = -1) -> tuple[list[dict[str, Any]], int]:
        """返回 id > after 的条目与下一个游标。`after=-1` 表示从头。"""
        with self._lock:
            items = [dict(item) for item in self._items if item["id"] > after]
            nxt = items[-1]["id"] if items else after
        return items, nxt

    def wait(self, after: int, timeout: float = 15.0) -> list[dict[str, Any]]:
        """阻塞等待 id > after 的新条目（SSE 用）；超时返回空列表。"""
        deadline = time.monotonic() + timeout
        with self._cond:
            while True:
                items = [dict(item) for item in self._items if item["id"] > after]
                if items:
                    return items
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return []
                self._cond.wait(remaining)


def install(buffer: LogBuffer, level: int = logging.INFO) -> LogBuffer:
    """把缓冲挂到 root logger（幂等：重复调用不会重复挂）。"""
    buffer.setLevel(level)
    root = logging.getLogger()
    if not any(isinstance(h, LogBuffer) for h in root.handlers):
        root.addHandler(buffer)
        if root.level > level:
            root.setLevel(level)
    return buffer
