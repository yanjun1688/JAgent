"""DSH 上下文管理数据模型与 Token 估算。"""

from __future__ import annotations

import json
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


def estimate_message_tokens(message: Mapping[str, Any]) -> int:
    """Estimate one model message including tool calls / tool result linkage.

    The budget must count what is actually sent to the model, not only human
    visible ``content``. Assistant tool-call messages and tool results are first
    class history now, so their payloads participate in the same estimate.
    """
    parts: list[str] = [str(message.get("role") or "")]
    content = message.get("content")
    if isinstance(content, str):
        parts.append(content)
    elif content is not None:
        parts.append(json.dumps(content, ensure_ascii=False))
    tool_calls = message.get("tool_calls")
    if tool_calls:
        parts.append(json.dumps(tool_calls, ensure_ascii=False, separators=(",", ":")))
    tool_call_id = message.get("tool_call_id")
    if tool_call_id:
        parts.append(str(tool_call_id))
    return estimate_tokens("\n".join(part for part in parts if part))


def estimate_messages_tokens(messages: list[dict[str, Any]] | tuple[dict[str, Any], ...]) -> int:
    """Estimate the complete model-visible message list with one shared formula."""
    return sum(estimate_message_tokens(message) for message in messages)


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
    compacted_events: int = 0

    @property
    def summary(self) -> str:
        """Backward-compatible UI/tool name for the checkpoint summary."""
        return self.summary_text

    @property
    def tokens_saved_est(self) -> int:
        """Backward-compatible UI/tool name for the saved-token estimate."""
        return self.saved_tokens_est

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class AssembledContext:
    session_id: str
    system_prompt: str
    prefix_hash: str
    breakdown: tuple[SectionBreakdown, ...]
    derived_messages: list[dict[str, Any]]
    total_tokens_est: int
    compacted_count: int = 0
    budget_limit_tokens: int = 0
