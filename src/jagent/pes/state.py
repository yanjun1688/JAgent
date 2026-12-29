"""三级记忆 + 写回系统。

记忆三级（淘宝"三个拆"的第二条）：

* **请求级** —— `request_id`，进程内 dict，用完即释放，**不落库**；
* **会话级** —— `session_id`，跨请求保持多轮上下文；
* **共享级** —— `namespace`，跨 Agent 的知识配置。

写回（D-PES-014）：`target` 固定白名单 —— 只有 `content_status`（`kv/*` 已收窄）。
白名单在代码里判一次，DB 层再加一道 CHECK。
"""

from __future__ import annotations

import json
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any

from .contracts import digest_of

WRITEBACK_TARGETS = ("content_status",)

_SCHEMA = """
CREATE TABLE IF NOT EXISTS mem_session (
    session_id TEXT NOT NULL, key TEXT NOT NULL, value TEXT NOT NULL,
    updated_at REAL NOT NULL, PRIMARY KEY(session_id, key)
);
CREATE TABLE IF NOT EXISTS mem_shared (
    namespace TEXT NOT NULL, key TEXT NOT NULL, value TEXT NOT NULL,
    updated_at REAL NOT NULL, PRIMARY KEY(namespace, key)
);
CREATE TABLE IF NOT EXISTS writeback (
    request_id TEXT NOT NULL, target TEXT NOT NULL,
    payload TEXT NOT NULL, committed_at REAL NOT NULL,
    PRIMARY KEY(request_id, target),
    CHECK (target = 'content_status' OR target LIKE 'kv/%')  -- 旧行兼容；应用层只放 content_status
);
CREATE TABLE IF NOT EXISTS session_tool_grants (
    session_id TEXT NOT NULL, tool TEXT NOT NULL,
    request_id TEXT NOT NULL DEFAULT '', approval_id TEXT NOT NULL DEFAULT '',
    granted_at REAL NOT NULL,
    PRIMARY KEY(session_id, tool)
);
CREATE TABLE IF NOT EXISTS conversation_memory (
    session_id TEXT PRIMARY KEY,
    summary TEXT NOT NULL,
    facts TEXT NOT NULL,
    through_seq INTEGER NOT NULL,
    updated_at REAL NOT NULL
);
"""


class WritebackError(ValueError):
    """target 不在白名单，或写回失败。"""


def target_allowed(target: str) -> bool:
    # `kv/*` 曾经是"写外部记忆"的预留分支，但记忆已改走 `mem_session`；
    # 保留它只会让白名单看起来支持一个没人用的目标。旧库里的历史行不受影响。
    return target in WRITEBACK_TARGETS


class PesState:
    """记忆与写回的本地实现（SQLite）。

    请求级记忆刻意不在这里：它定义就是"用完即释放"，放进 `AgentContext`。
    """

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(str(self.path), check_same_thread=False)
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.executescript(_SCHEMA)
        self._conn.commit()

    # ------------------------------------------------------------- memory --
    def session_get(self, session_id: str) -> dict[str, str]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT key, value FROM mem_session WHERE session_id = ? ORDER BY key", (session_id,)
            ).fetchall()
        return {str(k): str(v) for k, v in rows}

    def session_put(self, session_id: str, values: dict[str, str]) -> None:
        if not values:
            return
        now = time.time()
        with self._lock:
            self._conn.executemany(
                "INSERT INTO mem_session(session_id, key, value, updated_at) VALUES (?,?,?,?)"
                " ON CONFLICT(session_id, key) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at",
                [(session_id, str(k), str(v), now) for k, v in values.items()],
            )
            self._conn.commit()

    def shared_get(self, namespace: str) -> dict[str, str]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT key, value FROM mem_shared WHERE namespace = ? ORDER BY key", (namespace,)
            ).fetchall()
        return {str(k): str(v) for k, v in rows}

    def shared_put(self, namespace: str, values: dict[str, str]) -> None:
        if not values:
            return
        now = time.time()
        with self._lock:
            self._conn.executemany(
                "INSERT INTO mem_shared(namespace, key, value, updated_at) VALUES (?,?,?,?)"
                " ON CONFLICT(namespace, key) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at",
                [(namespace, str(k), str(v), now) for k, v in values.items()],
            )
            self._conn.commit()

    # --------------------------------------------------------- approvals --
    def grant_session_tool(
        self,
        session_id: str,
        tool: str,
        *,
        request_id: str = "",
        approval_id: str = "",
    ) -> None:
        """记住该会话中已人工批准过的工具；不进入给模型看的会话记忆。"""
        if not session_id or not tool:
            raise ValueError("session_id and tool are required")
        with self._lock:
            self._conn.execute(
                "INSERT INTO session_tool_grants(session_id, tool, request_id, approval_id, granted_at)"
                " VALUES (?,?,?,?,?) ON CONFLICT(session_id, tool) DO UPDATE SET"
                " request_id=excluded.request_id, approval_id=excluded.approval_id, granted_at=excluded.granted_at",
                (session_id, tool, request_id, approval_id, time.time()),
            )
            self._conn.commit()

    def session_tool_grants(self, session_id: str) -> frozenset[str]:
        """返回该会话当前已获复用的工具名；空会话不授予任何能力。"""
        if not session_id:
            return frozenset()
        with self._lock:
            rows = self._conn.execute(
                "SELECT tool FROM session_tool_grants WHERE session_id = ?", (session_id,)
            ).fetchall()
        return frozenset(str(row[0]) for row in rows)

    def revoke_session_tool_grant(self, session_id: str, tool: str) -> bool:
        with self._lock:
            cursor = self._conn.execute(
                "DELETE FROM session_tool_grants WHERE session_id = ? AND tool = ?", (session_id, tool)
            )
            self._conn.commit()
        return cursor.rowcount > 0

    # ---------------------------------------------------------- writeback --
    def conversation_get(self, session_id: str) -> dict[str, Any] | None:
        """读取该会话的压缩长期记忆（派生缓存）；无则 None。"""
        with self._lock:
            row = self._conn.execute(
                "SELECT summary, facts, through_seq FROM conversation_memory WHERE session_id = ?",
                (session_id,),
            ).fetchone()
        if row is None:
            return None
        try:
            facts = json.loads(row[1])
        except (TypeError, ValueError):
            facts = []
        return {
            "summary": str(row[0]),
            "facts": [str(item) for item in facts] if isinstance(facts, list) else [],
            "through_seq": int(row[2]),
        }

    def conversation_put(
        self, session_id: str, *, summary: str, facts: list[str] | tuple[str, ...], through_seq: int
    ) -> None:
        with self._lock:
            self._conn.execute(
                "INSERT INTO conversation_memory(session_id, summary, facts, through_seq, updated_at)"
                " VALUES (?,?,?,?,?) ON CONFLICT(session_id) DO UPDATE SET summary=excluded.summary,"
                " facts=excluded.facts, through_seq=excluded.through_seq, updated_at=excluded.updated_at",
                (session_id, summary, json.dumps(list(facts), ensure_ascii=False), int(through_seq), time.time()),
            )
            self._conn.commit()

    def commit(self, request_id: str, target: str, payload: dict[str, Any]) -> str:
        """写回并返回 payload digest。target 不在白名单直接拒（不静默忽略）。"""
        if not target_allowed(target):
            raise WritebackError(f"writeback target not allowed: {target!r}")
        body = json.dumps(payload, ensure_ascii=False, sort_keys=True)
        digest = digest_of({"payload": body})
        with self._lock:
            self._conn.execute(
                "INSERT INTO writeback(request_id, target, payload, committed_at) VALUES (?,?,?,?)"
                " ON CONFLICT(request_id, target) DO UPDATE SET payload=excluded.payload,"
                " committed_at=excluded.committed_at",
                (request_id, target, body, time.time()),
            )
            self._conn.commit()
        return digest

    def read_back(self, request_id: str) -> dict[str, Any]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT target, payload FROM writeback WHERE request_id = ? ORDER BY target", (request_id,)
            ).fetchall()
        return {str(t): str(p) for t, p in rows}

    def latest_for_target(self, target: str) -> str | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT payload FROM writeback WHERE target = ? ORDER BY committed_at DESC LIMIT 1", (target,)
            ).fetchone()
        return None if row is None else str(row[0])

    def close(self) -> None:
        self._conn.close()
