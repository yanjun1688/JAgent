"""JAgent v8 · 事件存储（append-only）。

只有 append 和 read，没有 update / delete。
seq 全局单调；digest 覆盖上一条事件的 digest，重放两次必须得到同一个尾 digest。

参考了 harness/layers/kernel/store.py 的做法（sqlite + 事务 + expected_seq 乐观并发），
但表结构按 v8 重写：v8 没有 attempt 表和 reconcile claim 表，事件按 session/run 过滤。
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Iterable, Sequence

from ..contracts import (
    SCHEMA_VERSION,
    Event,
    EventDraft,
    EventType,
    RunStateError,
    payload_job_id,
    payload_run_id,
    validate_draft,
)

SCHEMA = """
CREATE TABLE IF NOT EXISTS events (
    seq            INTEGER PRIMARY KEY AUTOINCREMENT,
    event_id       TEXT    NOT NULL UNIQUE,
    type           TEXT    NOT NULL,
    payload        TEXT    NOT NULL,
    session_id     TEXT    NOT NULL,
    step_id        TEXT,
    at             REAL    NOT NULL,
    schema_version INTEGER NOT NULL,
    digest         TEXT    NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_events_session ON events(session_id, seq);
"""


class SeqConflictError(RunStateError):
    pass


class TamperedHistoryError(RuntimeError):
    """事件日志被改过（哈希链对不上）。只可能是外部写入了文件。"""

    def __init__(self, seq: int) -> None:
        self.seq = seq
        super().__init__(f"event log chain broken at seq {seq}: history was modified")


class EventStore:
    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._read_lock = threading.RLock()
        self._cond = threading.Condition()
        self._closed = False
        self.write_lock = threading.RLock()
        self._conn = sqlite3.connect(str(self.path), check_same_thread=False)
        self._read_conn = sqlite3.connect(str(self.path), check_same_thread=False)
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._read_conn.execute("PRAGMA journal_mode=WAL")
        self._conn.executescript(SCHEMA)
        self._conn.commit()
        row = self._conn.execute("SELECT COALESCE(MAX(seq), 0) FROM events").fetchone()
        self._latest_seq = int(row[0]) if row else 0
        self._cache_valid = False
        self._cache_data_version = -1
        self._cache_max_seq = 0
        self._cached_events: list[Event] = []
        self._by_session: dict[str, list[Event]] = {}
        self._by_run: dict[str, list[Event]] = {}
        self._by_job: dict[str, list[Event]] = {}

    # ---------------------------------------------------------------- write --
    def append(self, drafts: Sequence[EventDraft], expected_seq: int | None = None) -> list[Event]:
        """原子写一批。expected_seq 不匹配时抛 SeqConflictError（乐观并发）。"""
        if not drafts:
            return []
        for draft in drafts:
            validate_draft(draft)
        # BUG2-10：严格 JSON 预序列化——NaN/inf 在拿锁开事务之前就被拒，
        # 日志里永远不会出现非标准 JSON 字面量（"写得进、投不出"比失败更糟）。
        payload_jsons = [
            json.dumps(draft.payload, ensure_ascii=False, sort_keys=True, allow_nan=False) for draft in drafts
        ]

        with self._lock:
            cur = self._conn.cursor()
            try:
                cur.execute("BEGIN IMMEDIATE")
                if expected_seq is not None:
                    actual = cur.execute("SELECT COALESCE(MAX(seq), 0) FROM events").fetchone()[0]
                    if actual != expected_seq:
                        raise SeqConflictError(f"expected seq {expected_seq}, actual {actual}")

                row = cur.execute("SELECT seq, digest FROM events ORDER BY seq DESC LIMIT 1").fetchone()
                prev_seq, prev_digest = (row[0], row[1]) if row else (0, "")
                now = time.time()
                out: list[Event] = []
                for offset, draft in enumerate(drafts, start=1):
                    seq = prev_seq + offset
                    event_id = uuid.uuid4().hex
                    payload_json = payload_jsons[offset - 1]
                    digest = _digest(prev_digest, seq, draft.type.value, draft.payload)
                    cur.execute(
                        "INSERT INTO events (seq, event_id, type, payload, session_id, step_id, at,"
                        " schema_version, digest) VALUES (?,?,?,?,?,?,?,?,?)",
                        (
                            seq,
                            event_id,
                            draft.type.value,
                            payload_json,
                            draft.session_id,
                            draft.step_id,
                            now,
                            SCHEMA_VERSION,
                            digest,
                        ),
                    )
                    prev_digest = digest
                    out.append(
                        Event(
                            event_id=event_id,
                            seq=seq,
                            type=draft.type,
                            payload=draft.payload,
                            session_id=draft.session_id,
                            step_id=draft.step_id,
                            at=now,
                            schema_version=SCHEMA_VERSION,
                            digest=digest,
                        )
                    )
                cur.execute("COMMIT")
                with self._read_lock:
                    if self._cache_valid and self._cache_max_seq == prev_seq:
                        self._index_events(out)
                        self._cache_max_seq = out[-1].seq
                        dv_row = self._read_conn.execute("PRAGMA data_version").fetchone()
                        self._cache_data_version = int(dv_row[0]) if dv_row else -1
                with self._cond:
                    self._latest_seq = out[-1].seq
                    self._cond.notify_all()
                return out
            except Exception:
                cur.execute("ROLLBACK")
                raise

    # ----------------------------------------------------------------- read --
    def read(
        self,
        *,
        session_id: str | None = None,
        run_id: str | None = None,
        job_id: str | None = None,
        since_seq: int = 0,
    ) -> list[Event]:
        # BUG2-07：哈希链从第一条锚定，任何过滤读都可能"跳过"被篡改的行。
        # 先取全量、校验整条链，再在内存里过滤——篡改无论从哪个入口读都暴露。
        with self._read_lock:
            dv_row = self._read_conn.execute("PRAGMA data_version").fetchone()
            dv = int(dv_row[0]) if dv_row else -1
            if not self._cache_valid or dv != self._cache_data_version or self._cache_max_seq != self._latest_seq:
                rows = self._read_conn.execute(
                    "SELECT seq, event_id, type, payload, session_id, step_id, at,"
                    " schema_version, digest FROM events ORDER BY seq"
                ).fetchall()
                # 哈希链先按原始类型字符串校验（旧事件的类型已从 EventType 删除，
                # 但仍要覆盖在链里）；校验通过后再跳过已删除类型，旧账本仍可读。
                decoded_payloads = self._verify_rows(rows)
                rebuilt: list[Event] = []
                for r, payload in zip(rows, decoded_payloads, strict=True):
                    try:
                        event_type = EventType(r[2])
                    except ValueError:
                        continue
                    rebuilt.append(
                        Event(
                            event_id=r[1],
                            seq=r[0],
                            type=event_type,
                            payload=payload,
                            session_id=r[4],
                            step_id=r[5],
                            at=r[6],
                            schema_version=r[7],
                            digest=r[8],
                        )
                    )
                self._cached_events = []
                self._by_session = {}
                self._by_run = {}
                self._by_job = {}
                self._index_events(rebuilt)
                self._cache_max_seq = rows[-1][0] if rows else 0
                self._cache_data_version = dv
                self._cache_valid = True

            if run_id is not None:
                events = list(self._by_run.get(run_id, ()))
                if session_id is not None:
                    events = [e for e in events if e.session_id == session_id]
                if job_id is not None:
                    events = [e for e in events if payload_job_id(e) == job_id]
            elif job_id is not None:
                events = list(self._by_job.get(job_id, ()))
                if session_id is not None:
                    events = [e for e in events if e.session_id == session_id]
            elif session_id is not None:
                events = list(self._by_session.get(session_id, ()))
            else:
                events = list(self._cached_events)

        if since_seq:
            events = [e for e in events if e.seq > since_seq]
        return events

    def _index_events(self, events: Sequence[Event]) -> None:
        for ev in events:
            self._cached_events.append(ev)
            self._by_session.setdefault(ev.session_id, []).append(ev)
            rid = payload_run_id(ev)
            if rid is not None:
                self._by_run.setdefault(rid, []).append(ev)
            jid = payload_job_id(ev)
            if jid is not None:
                self._by_job.setdefault(jid, []).append(ev)

    @staticmethod
    def _verify_rows(rows: list[Any]) -> list[dict[str, Any]]:
        """按原始 type 文本校验整条哈希链，并复用解码后的 payload 避免二次 json.loads。"""
        prev = ""
        decoded: list[dict[str, Any]] = []
        for r in rows:
            payload = json.loads(r[3])
            expected = _digest(prev, r[0], str(r[2]), payload)
            if r[8] != expected:
                raise TamperedHistoryError(r[0])
            prev = r[8]
            decoded.append(payload)
        return decoded

    def max_seq(self) -> int:
        with self._cond:
            return self._latest_seq

    def wait_for_new(self, after_seq: int, timeout: float = 15.0) -> int:
        """阻塞等待直到出现 seq > after_seq 的新事件、超时或存储关闭。"""
        deadline = time.monotonic() + max(0.0, float(timeout))
        with self._cond:
            while not self._closed and self._latest_seq <= after_seq:
                remaining = deadline - time.monotonic()
                if remaining <= 0.0:
                    break
                self._cond.wait(timeout=remaining)
            return self._latest_seq

    def close_waiters(self) -> None:
        """唤醒所有挂起的 SSE/事件等待方，使其在停机前立即退出。"""
        with self._cond:
            self._closed = True
            self._cond.notify_all()

    def close(self) -> None:
        self.close_waiters()
        self._conn.close()
        self._read_conn.close()

    # ------------------------------------------------------------------ ctx --
    def __enter__(self) -> "EventStore":
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()


def replay_digest(events: Iterable[Event]) -> str:
    """重放指纹：同一事件流 => 同一 digest。用于「重放两次一致」的断言。"""
    acc = ""
    for event in events:
        acc = _digest(acc, event.seq, event.type.value, event.payload)
    return acc


def _digest(prev: str, seq: int, type_name: str, payload: dict[str, Any]) -> str:
    body = json.dumps(
        {"prev": prev, "seq": seq, "type": type_name, "payload": payload},
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(body.encode("utf-8")).hexdigest()
