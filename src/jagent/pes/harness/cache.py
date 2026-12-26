"""只读工具进程内 TTL 缓存（确定性内核）。

仅缓存 `readonly=True` 且非本地 `fs.*` 的外部工具成功结果；失败结果与写工具绝不进缓存。
"""

from __future__ import annotations

import copy
import os
import threading
import time
from collections import OrderedDict
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

from ..contracts import ToolResult, digest_of

DEFAULT_CACHE_TTL_S = 60.0
DEFAULT_CACHE_MAX_ENTRIES = 256
CACHE_TTL_ENVS: tuple[str, ...] = ("JAGENT_TOOL_CACHE_TTL_S", "TOOL_CACHE_TTL_S")


@dataclass(frozen=True)
class _CacheEntry:
    result: ToolResult
    expires_at: float


class ReadOnlyToolCache:
    """线程安全的只读工具结果 TTL 缓存。"""

    def __init__(
        self,
        *,
        ttl_s: float = DEFAULT_CACHE_TTL_S,
        max_entries: int = DEFAULT_CACHE_MAX_ENTRIES,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.ttl_s = max(0.0, float(ttl_s))
        self.max_entries = max(1, int(max_entries))
        self._clock = clock
        self._lock = threading.Lock()
        self._entries: OrderedDict[str, _CacheEntry] = OrderedDict()

    @staticmethod
    def _key(tool_name: str, spec_version: str, args: Mapping[str, Any]) -> str:
        return f"{tool_name}@{spec_version}:{digest_of(dict(args))}"

    def get(self, tool_name: str, spec_version: str, args: Mapping[str, Any]) -> ToolResult | None:
        if self.ttl_s <= 0.0:
            return None
        key = self._key(tool_name, spec_version, args)
        now = self._clock()
        with self._lock:
            entry = self._entries.get(key)
            if entry is None:
                return None
            if now >= entry.expires_at:
                self._entries.pop(key, None)
                return None
            self._entries.move_to_end(key)
            return copy.deepcopy(entry.result)

    def put(self, tool_name: str, spec_version: str, args: Mapping[str, Any], result: ToolResult) -> None:
        if self.ttl_s <= 0.0 or not result.ok:
            return
        key = self._key(tool_name, spec_version, args)
        expires_at = self._clock() + self.ttl_s
        with self._lock:
            self._entries[key] = _CacheEntry(result=copy.deepcopy(result), expires_at=expires_at)
            self._entries.move_to_end(key)
            while len(self._entries) > self.max_entries:
                self._entries.popitem(last=False)

    def clear(self) -> None:
        with self._lock:
            self._entries.clear()

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> ReadOnlyToolCache:
        values: Mapping[str, str] = os.environ if env is None else env
        raw = ""
        for name in CACHE_TTL_ENVS:
            val = values.get(name)
            if isinstance(val, str) and val.strip():
                raw = val.strip()
                break
        try:
            ttl_s = float(raw) if raw else DEFAULT_CACHE_TTL_S
        except ValueError:
            ttl_s = DEFAULT_CACHE_TTL_S
        return cls(ttl_s=ttl_s)
