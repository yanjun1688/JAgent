"""DSH Append-Only 会话上下文日志（JSONL + 写穿内存缓存）。"""

from __future__ import annotations

import json
import re
import threading
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from .models import ContextEvent, utc_now

_SAFE_SESSION_RE = re.compile(r"[^a-zA-Z0-9._-]+")


def _safe_filename(session_id: str) -> str:
    cleaned = _SAFE_SESSION_RE.sub("_", session_id.strip()) or "default"
    return f"{cleaned}.jsonl"


class ContextLogStore:
    """线程安全的只追加上下文事件存储（Write-Through 写穿缓存）。"""

    def __init__(self, root: str | Path) -> None:
        self.root = Path(root)
        self._lock = threading.Lock()
        self._cache: dict[str, list[ContextEvent]] = {}
        self._session_ids: dict[str, str] = {}
        self._preload()

    def _preload(self) -> None:
        if not self.root.is_dir():
            return
        for path in sorted(self.root.glob("*.jsonl")):
            events = self._read_file(path)
            if not events:
                continue
            sid = events[0].session_id or path.stem
            self._cache[sid] = events
            self._session_ids[path.stem] = sid

    def _read_file(self, path: Path) -> list[ContextEvent]:
        out: list[ContextEvent] = []
        try:
            for line in path.read_text(encoding="utf-8").splitlines():
                line = line.strip()
                if not line:
                    continue
                raw = json.loads(line)
                if isinstance(raw, Mapping):
                    out.append(ContextEvent.from_dict(raw))
        except (OSError, ValueError):
            return []
        return out

    def append(self, session_id: str, kind: str, payload: Mapping[str, Any]) -> ContextEvent:
        sid = session_id.strip() or "default"
        with self._lock:
            existing = list(self._cache.get(sid, ()))
            seq = (existing[-1].seq + 1) if existing else 1
            ev = ContextEvent(seq=seq, kind=kind, session_id=sid, ts=utc_now(), payload=dict(payload))
            self.root.mkdir(parents=True, exist_ok=True)
            path = self.root / _safe_filename(sid)
            with path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(ev.to_dict(), ensure_ascii=False) + "\n")
            existing.append(ev)
            self._cache[sid] = existing
            self._session_ids[path.stem] = sid
            return ev

    def read_events(self, session_id: str) -> list[ContextEvent]:
        with self._lock:
            return list(self._cache.get(session_id, ()))

    def list_sessions(self) -> list[str]:
        with self._lock:
            return sorted(self._cache.keys())

    def delete_session(self, session_id: str) -> bool:
        sid = session_id.strip()
        if not sid:
            return False
        with self._lock:
            existed = sid in self._cache
            self._cache.pop(sid, None)
            path = self.root / _safe_filename(sid)
            self._session_ids.pop(path.stem, None)
            if path.is_file():
                path.unlink()
                existed = True
            return existed
