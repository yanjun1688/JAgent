"""DSH 上下文管理数据模型与 Token 估算。"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from typing import Any, Literal

CompactionTrigger = Literal["pressure", "context-overflow", "manual"]


def utc_now() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def estimate_tokens(text: str) -> int:
    """保守估算中英文混合文本 Token 数（~3 chars/token）。"""
    if not text:
        return 0
    return max(1, (len(text) + 2) // 3)


@dataclass(frozen=True)
class PromptSection:
    name: str
    order: int
    template: str
    is_dynamic: bool = False
    interpolate: bool = True


@dataclass(frozen=True)
class SectionBreakdown:
    name: str
    order: int
    is_dynamic: bool
    chars: int
    tokens_est: int

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class RenderedPrompt:
    system_prompt: str
    prefix_hash: str
    breakdown: tuple[SectionBreakdown, ...]
    total_tokens_est: int


@dataclass(frozen=True)
class ContextEvent:
    seq: int
    kind: str
    session_id: str
    ts: str
    payload: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any]) -> ContextEvent:
        return cls(
            seq=int(raw.get("seq") or 0),
            kind=str(raw.get("kind") or ""),
            session_id=str(raw.get("session_id") or ""),
            ts=str(raw.get("ts") or ""),
            payload=dict(raw.get("payload") or {}),
        )


@dataclass(frozen=True)
class CompactionResult:
    session_id: str
    trigger: CompactionTrigger
    covered_start_seq: int
    covered_end_seq: int
    summary_text: str
    saved_tokens_est: int

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class AssembledContext:
    session_id: str
    system_prompt: str
    prefix_hash: str
    breakdown: tuple[SectionBreakdown, ...]
    derived_messages: list[dict[str, str]]
    total_tokens_est: int
    compacted_count: int = 0
