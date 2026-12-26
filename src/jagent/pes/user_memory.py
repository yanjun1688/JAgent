"""跨会话用户长期记忆（混合模式：显式记住 + 后台轻量提炼 + 透明审批）。

按 `user_id`（默认 `"default"`）隔离，支持语义记忆（`semantic`）与情景经验（`episodic`）。
"""

from __future__ import annotations

import json
import re
import threading
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from .llm_text import parse_json_object
from .ports import ModelPort

ALLOWED_MEMORY_KINDS: frozenset[str] = frozenset({"semantic", "episodic"})
ALLOWED_MEMORY_SOURCES: frozenset[str] = frozenset({"manual", "explicit_chat", "auto_extracted"})
ALLOWED_MEMORY_STATUSES: frozenset[str] = frozenset({"active", "pending", "dismissed"})
MAX_MEMORY_CHARS = 400

_EXPLICIT_RE = re.compile(
    r"^\s*(?:请|麻烦)?(?:帮我)?(?:以后|长期)?(?:记住|牢记|记一下)[：:\s,，]+(.+?)\s*$",
    re.DOTALL,
)

_EXTRACT_SYSTEM = (
    "你是一个跨会话长期记忆提炼器。只从本轮对话中提取**真正值得在未来新对话里长期保留**的信息：\n"
    "- semantic：用户的稳定偏好（输出格式/语言/工具习惯）、常用项目ID或固定约定；\n"
    "- episodic：跨会话可复用的排障经验或踩坑结论。\n"
    "绝不提取一次性闲聊、临时文件名或无通用价值的细节。\n"
    '如果没有值得长期保留的内容，必须返回 {"memories": []}。\n'
    '只输出一个 JSON 对象：{"memories":[{"kind":"semantic|episodic","content":"...","tags":["..."]}]}'
)


def _utc_now() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _norm_user_id(user_id: str | None) -> str:
    cleaned = (user_id or "").strip()
    return cleaned or "default"


def _norm_text(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "").strip().lower())


def detect_explicit_memory(text: str) -> str | None:
    """识别用户显式“记住：...”指令，命中则返回提纯后的记忆内容。"""
    match = _EXPLICIT_RE.match(text or "")
    if not match:
        return None
    body = match.group(1).strip()
    return body[:MAX_MEMORY_CHARS] if body else None


def extract_memory_candidates(model: ModelPort, user_text: str, conclusion: str) -> list[dict[str, Any]]:
    """使用轻量非思考模型从一轮已完成对话中提炼 0~2 条长期记忆候选。"""
    if len((user_text or "").strip()) < 6 or not (conclusion or "").strip():
        return []
    prompt = f"用户请求：\n{user_text[:800]}\n\n执行结论：\n{conclusion[:1000]}"
    try:
        reply = model.complete(system=_EXTRACT_SYSTEM, prompt=prompt, temperature=0.0, thinking="disabled")
    except Exception:
        return []
    parsed = parse_json_object(str(getattr(reply, "text", "") or ""))
    if not isinstance(parsed, dict):
        return []
    raw_items = parsed.get("memories")
    if not isinstance(raw_items, list):
        return []
    out: list[dict[str, Any]] = []
    for entry in raw_items[:2]:
        if not isinstance(entry, dict):
            continue
        content = str(entry.get("content") or "").strip()[:MAX_MEMORY_CHARS]
        if not content:
            continue
        kind = str(entry.get("kind") or "semantic").strip().lower()
        if kind not in ALLOWED_MEMORY_KINDS:
            kind = "semantic"
        raw_tags = entry.get("tags")
        tags = (
            [str(t).strip()[:32] for t in (raw_tags or ()) if str(t).strip()][:5] if isinstance(raw_tags, list) else []
        )
        out.append({"kind": kind, "content": content, "tags": tags})
    return out


@dataclass(frozen=True)
class UserMemoryItem:
    id: str
    user_id: str
    kind: str
    content: str
    tags: tuple[str, ...]
    source: str
    status: str
    created_at: str
    updated_at: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "user_id": self.user_id,
            "kind": self.kind,
            "content": self.content,
            "tags": list(self.tags),
            "source": self.source,
            "status": self.status,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> UserMemoryItem:
        kind = str(data.get("kind") or "semantic")
        source = str(data.get("source") or "manual")
        status = str(data.get("status") or "active")
        return cls(
            id=str(data.get("id") or f"mem_{uuid.uuid4().hex[:8]}"),
            user_id=_norm_user_id(str(data.get("user_id") or "")),
            kind=kind if kind in ALLOWED_MEMORY_KINDS else "semantic",
            content=str(data.get("content") or "").strip()[:MAX_MEMORY_CHARS],
            tags=tuple(str(t).strip() for t in (data.get("tags") or ()) if str(t).strip()),
            source=source if source in ALLOWED_MEMORY_SOURCES else "manual",
            status=status if status in ALLOWED_MEMORY_STATUSES else "active",
            created_at=str(data.get("created_at") or _utc_now()),
            updated_at=str(data.get("updated_at") or _utc_now()),
        )


@dataclass(frozen=True)
class MemorySettings:
    auto_extract: bool = True
    auto_approve: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {"auto_extract": self.auto_extract, "auto_approve": self.auto_approve}

    @classmethod
    def from_dict(cls, data: Mapping[str, Any] | dict[str, Any] | None) -> MemorySettings:
        if not isinstance(data, dict):
            return cls()
        return cls(
            auto_extract=bool(data.get("auto_extract", True)),
            auto_approve=bool(data.get("auto_approve", False)),
        )


class UserMemoryStore:
    """线程安全的本地 JSON 用户长期记忆存储（按 `user_id` 隔离）。"""

    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self._lock = threading.Lock()

    def _read_unlocked(self) -> dict[str, Any]:
        if not self.path.is_file():
            return {"settings": {}, "items": []}
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {"settings": {}, "items": []}
        if not isinstance(raw, dict):
            return {"settings": {}, "items": []}
        return {
            "settings": dict(raw.get("settings") or {}),
            "items": [dict(i) for i in (raw.get("items") or ()) if isinstance(i, dict)],
        }

    def _write_unlocked(self, data: dict[str, Any]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(self.path)

    def get_settings(self, user_id: str = "default") -> MemorySettings:
        uid = _norm_user_id(user_id)
        with self._lock:
            data = self._read_unlocked()
            return MemorySettings.from_dict(data["settings"].get(uid))

    def update_settings(
        self,
        user_id: str = "default",
        *,
        auto_extract: bool | None = None,
        auto_approve: bool | None = None,
    ) -> MemorySettings:
        uid = _norm_user_id(user_id)
        with self._lock:
            data = self._read_unlocked()
            cur = MemorySettings.from_dict(data["settings"].get(uid))
            nxt = MemorySettings(
                auto_extract=cur.auto_extract if auto_extract is None else bool(auto_extract),
                auto_approve=cur.auto_approve if auto_approve is None else bool(auto_approve),
            )
            data["settings"][uid] = nxt.to_dict()
            self._write_unlocked(data)
            return nxt

    def list_items(self, user_id: str = "default", *, status: str = "all") -> list[UserMemoryItem]:
        uid = _norm_user_id(user_id)
        with self._lock:
            data = self._read_unlocked()
        items = [UserMemoryItem.from_dict(raw) for raw in data["items"]]
        filtered = [i for i in items if i.user_id == uid and (status == "all" or i.status == status)]
        filtered.sort(key=lambda i: i.updated_at, reverse=True)
        return filtered

    def add(
        self,
        content: str,
        *,
        user_id: str = "default",
        kind: str = "semantic",
        tags: Sequence[str] = (),
        source: str = "manual",
        status: str = "active",
    ) -> UserMemoryItem:
        clean = (content or "").strip()[:MAX_MEMORY_CHARS]
        if not clean:
            raise ValueError("memory content must not be empty")
        if kind not in ALLOWED_MEMORY_KINDS:
            raise ValueError(f"unsupported memory kind: {kind!r}")
        if source not in ALLOWED_MEMORY_SOURCES:
            raise ValueError(f"unsupported memory source: {source!r}")
        if status not in ALLOWED_MEMORY_STATUSES:
            raise ValueError(f"unsupported memory status: {status!r}")
        uid = _norm_user_id(user_id)
        norm = _norm_text(clean)
        now = _utc_now()
        clean_tags = tuple(str(t).strip()[:32] for t in tags if str(t).strip())

        with self._lock:
            data = self._read_unlocked()
            for idx, raw in enumerate(data["items"]):
                existing = UserMemoryItem.from_dict(raw)
                if existing.user_id == uid and existing.status != "dismissed" and _norm_text(existing.content) == norm:
                    merged_status = "active" if (existing.status == "active" or status == "active") else existing.status
                    updated = UserMemoryItem(
                        id=existing.id,
                        user_id=uid,
                        kind=kind,
                        content=clean,
                        tags=clean_tags or existing.tags,
                        source=existing.source,
                        status=merged_status,
                        created_at=existing.created_at,
                        updated_at=now,
                    )
                    data["items"][idx] = updated.to_dict()
                    self._write_unlocked(data)
                    return updated

            item = UserMemoryItem(
                id=f"mem_{uuid.uuid4().hex[:8]}",
                user_id=uid,
                kind=kind,
                content=clean,
                tags=clean_tags,
                source=source,
                status=status,
                created_at=now,
                updated_at=now,
            )
            data["items"].append(item.to_dict())
            self._write_unlocked(data)
            return item

    def update(
        self,
        mem_id: str,
        *,
        content: str | None = None,
        kind: str | None = None,
        tags: Sequence[str] | None = None,
        status: str | None = None,
    ) -> UserMemoryItem:
        with self._lock:
            data = self._read_unlocked()
            for idx, raw in enumerate(data["items"]):
                cur = UserMemoryItem.from_dict(raw)
                if cur.id != mem_id:
                    continue
                new_content = cur.content if content is None else (content.strip()[:MAX_MEMORY_CHARS])
                if not new_content:
                    raise ValueError("memory content must not be empty")
                new_kind = cur.kind if kind is None else kind
                new_status = cur.status if status is None else status
                if new_kind not in ALLOWED_MEMORY_KINDS:
                    raise ValueError(f"unsupported memory kind: {new_kind!r}")
                if new_status not in ALLOWED_MEMORY_STATUSES:
                    raise ValueError(f"unsupported memory status: {new_status!r}")
                new_tags = cur.tags if tags is None else tuple(str(t).strip()[:32] for t in tags if str(t).strip())
                nxt = UserMemoryItem(
                    id=cur.id,
                    user_id=cur.user_id,
                    kind=new_kind,
                    content=new_content,
                    tags=new_tags,
                    source=cur.source,
                    status=new_status,
                    created_at=cur.created_at,
                    updated_at=_utc_now(),
                )
                data["items"][idx] = nxt.to_dict()
                self._write_unlocked(data)
                return nxt
        raise KeyError(mem_id)

    def approve(self, mem_id: str) -> UserMemoryItem:
        return self.update(mem_id, status="active")

    def dismiss(self, mem_id: str) -> UserMemoryItem:
        return self.update(mem_id, status="dismissed")

    def delete(self, mem_id: str) -> bool:
        with self._lock:
            data = self._read_unlocked()
            before = len(data["items"])
            data["items"] = [raw for raw in data["items"] if str(raw.get("id") or "") != mem_id]
            if len(data["items"]) == before:
                return False
            self._write_unlocked(data)
            return True

    def retrieve_for_prompt(
        self,
        user_id: str = "default",
        query: str = "",
        *,
        max_chars: int = 1500,
        limit: int = 8,
    ) -> str:
        """按相关性 + 更新时间有界召回当前用户的生效记忆。"""
        active = self.list_items(user_id=user_id, status="active")
        if not active:
            return ""
        q_tokens = {tok for tok in re.findall(r"[\w\u4e00-\u9fff]+", (query or "").lower()) if len(tok) >= 2}

        def _score(item: UserMemoryItem) -> tuple[int, str]:
            hay = f"{item.content} {' '.join(item.tags)}".lower()
            hits = sum(1 for tok in q_tokens if tok in hay)
            return (hits, item.updated_at)

        ranked = sorted(active, key=_score, reverse=True)[: max(1, limit)]
        lines: list[str] = []
        used = 0
        for item in ranked:
            prefix = "[语义偏好]" if item.kind == "semantic" else "[历史经验]"
            line = f"- {prefix} {item.content}"
            if used + len(line) + 1 > max_chars:
                break
            lines.append(line)
            used += len(line) + 1
        return "\n".join(lines)
