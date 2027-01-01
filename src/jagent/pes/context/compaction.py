"""JAgent 的上下文派生与压缩检查点（借鉴 DSH 的非破坏性 surface replace 思想）。

- 日志是唯一真源，这里只做投影，不修改历史事件；
- 摘要以 user 角色检查点进入模型可见历史，绝不作为 system 指令；
- 只有摘要真正缩小上下文才提交，没有摘要模型时保持原历史不动；
- 压缩区间以完整可见消息为单位，不允许截断 assistant tool_calls / tool 配对。
"""

from __future__ import annotations

import json
import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from ..ports import ModelPort, ModelUnavailable, NoModel
from .log_store import ContextLogStore
from .models import (
    CompactionResult,
    CompactionTrigger,
    ContextEvent,
    estimate_message_tokens,
    estimate_messages_tokens,
)

RUNTIME_CONTEXT_KIND = "context/runtime"
CHECKPOINT_TAG = "compacted-summary"
_SUMMARY_KIND = "compaction/summary"
_TOOL_CALLS_KIND = "turn/assistant_tool_calls"
_TOOL_RESULT_KIND = "copilot/tool_result"


@dataclass(frozen=True)
class HistoryItem:
    """One model-visible derived message with the log event that owns it."""

    seq: int
    kind: str
    message: dict[str, Any]
    covers_from: int | None = None


@dataclass(frozen=True)
class _SummaryRange:
    start: int
    end: int
    summary: str
    seq: int


def _covered_ranges(events: Sequence[ContextEvent]) -> list[_SummaryRange]:
    ranges: list[_SummaryRange] = []
    for ev in events:
        if ev.kind != _SUMMARY_KIND:
            continue
        start = int(ev.payload.get("covered_start_seq") or 0)
        end = int(ev.payload.get("covered_end_seq") or 0)
        summary = str(ev.payload.get("summary") or "")
        if start > 0 and end >= start and summary:
            ranges.append(_SummaryRange(start=start, end=end, summary=summary, seq=ev.seq))
    return ranges


def _active_ranges(ranges: Sequence[_SummaryRange]) -> list[_SummaryRange]:
    """A checkpoint that was itself covered by a later compaction is superseded."""
    return [r for r in ranges if not any(other.seq != r.seq and other.start <= r.seq <= other.end for other in ranges)]


def _checkpoint_message(summary: str) -> dict[str, Any]:
    return {"role": "user", "content": f"<{CHECKPOINT_TAG}>\n{summary}\n</{CHECKPOINT_TAG}>"}


def _tool_calls_from_payload(raw: Any) -> list[dict[str, Any]]:
    if not isinstance(raw, Sequence) or isinstance(raw, (str, bytes)):
        return []
    calls: list[dict[str, Any]] = []
    for index, item in enumerate(raw):
        if not isinstance(item, Mapping):
            continue
        name = str(item.get("name") or item.get("tool") or "")
        if not name:
            continue
        call_id = str(item.get("id") or f"call_{index}")
        arguments = item.get("arguments")
        if not isinstance(arguments, str):
            arguments = json.dumps(
                arguments if arguments is not None else {}, ensure_ascii=False, separators=(",", ":")
            )
        calls.append(
            {
                "id": call_id,
                "type": "function",
                "function": {"name": name, "arguments": arguments},
            }
        )
    return calls


def _event_to_item(ev: ContextEvent) -> HistoryItem | None:
    kind = ev.kind
    payload = ev.payload
    if kind == "turn/user":
        return HistoryItem(
            seq=ev.seq,
            kind=kind,
            message={"role": "user", "content": str(payload.get("content") or "")},
        )
    if kind == "turn/assistant":
        return HistoryItem(
            seq=ev.seq,
            kind=kind,
            message={"role": "assistant", "content": str(payload.get("content") or "")},
        )
    if kind == _TOOL_CALLS_KIND:
        calls = _tool_calls_from_payload(payload.get("tool_calls"))
        if not calls:
            return None
        message: dict[str, Any] = {"role": "assistant", "content": str(payload.get("content") or "")}
        message["tool_calls"] = calls
        return HistoryItem(seq=ev.seq, kind=kind, message=message)
    if kind == _TOOL_RESULT_KIND:
        call_id = payload.get("call_id")
        if not call_id:
            # Legacy events did not carry a call id and cannot be safely replayed
            # as an OpenAI-compatible tool message; keep them in the raw log only.
            return None
        observation = payload.get("observation")
        if not isinstance(observation, str):
            raw = payload.get("result")
            observation = json.dumps(payload if raw is None else raw, ensure_ascii=False)
        return HistoryItem(
            seq=ev.seq,
            kind=kind,
            message={"role": "tool", "tool_call_id": str(call_id), "content": observation},
        )
    if kind == RUNTIME_CONTEXT_KIND:
        text = payload.get("text")
        if not isinstance(text, str) or not text:
            return None
        return HistoryItem(seq=ev.seq, kind=kind, message={"role": "user", "content": text})
    return None


def derive_history_items(events: Sequence[ContextEvent]) -> list[HistoryItem]:
    """Fold the append-only log into current model-visible messages in order.

    A compaction summary is not itself a surface message: it is emitted at the
    position of the first covered message, exactly like replacing that span with
    a user-role checkpoint. Raw events remain in the log for audit/replay.
    """
    ranges = _covered_ranges(events)
    active = _active_ranges(ranges)
    emitted: set[int] = set()
    items: list[HistoryItem] = []
    for ev in events:
        active_covering = next((r for r in active if r.start <= ev.seq <= r.end), None)
        if active_covering is not None:
            if active_covering.seq not in emitted:
                emitted.add(active_covering.seq)
                items.append(
                    HistoryItem(
                        seq=active_covering.seq,
                        kind="compaction/checkpoint",
                        message=_checkpoint_message(active_covering.summary),
                        covers_from=active_covering.start,
                    )
                )
            continue
        if any(r.start <= ev.seq <= r.end for r in ranges):
            # Covered by a superseded compaction range: its content already
            # lives in a newer active summary, so it must stay hidden.
            continue
        if ev.kind == _SUMMARY_KIND:
            # The summary event is log metadata; its checkpoint was emitted when
            # the first covered message was visited (or it is superseded above).
            continue
        item = _event_to_item(ev)
        if item is not None:
            items.append(item)
    return items


def project_derived_history(events: Sequence[ContextEvent]) -> list[dict[str, Any]]:
    """Project the log into the exact message list the model receives."""
    return [item.message for item in derive_history_items(events)]


def latest_retained_runtime_sections(events: Sequence[ContextEvent]) -> list[dict[str, str]] | None:
    """Return sections of the newest runtime snapshot still on the surface.

    ``None`` means no retained snapshot exists (never created or hidden by a
    compaction), while an empty list is a retained "no runtime context" marker.
    """
    ranges = _covered_ranges(events)
    for ev in reversed(events):
        if ev.kind != RUNTIME_CONTEXT_KIND:
            continue
        if any(r.start <= ev.seq <= r.end for r in ranges):
            continue
        raw = ev.payload.get("sections")
        if not isinstance(raw, Sequence) or isinstance(raw, (str, bytes)):
            return []
        return [
            {"name": str(section.get("name") or ""), "text": str(section.get("text") or "")}
            for section in raw
            if isinstance(section, Mapping)
        ]
    return None


def _is_tool_call_item(item: HistoryItem) -> bool:
    return item.message.get("role") == "assistant" and bool(item.message.get("tool_calls"))


def _balanced_cut(items: Sequence[HistoryItem], cut: int) -> int:
    """Never split an assistant tool-call message from its tool results."""
    index = 0
    while index < len(items):
        if not _is_tool_call_item(items[index]):
            index += 1
            continue
        group_end = index + 1
        while group_end < len(items) and items[group_end].message.get("role") == "tool":
            group_end += 1
        if index < cut < group_end:
            return index
        index = group_end
    return cut


def _render_items_for_summary(items: Sequence[HistoryItem]) -> str:
    parts: list[str] = []
    for item in items:
        message = item.message
        role = str(message.get("role") or "")
        content = str(message.get("content") or "")
        if role == "assistant" and message.get("tool_calls"):
            if content:
                parts.append(f"[assistant]\n{content}")
            for call in message.get("tool_calls") or ():
                if not isinstance(call, Mapping):
                    continue
                raw_function = call.get("function")
                function: Mapping[str, Any] = raw_function if isinstance(raw_function, Mapping) else {}
                parts.append(
                    f"[assistant tool_call id={call.get('id')}]\n{function.get('name')}({function.get('arguments')})"
                )
            continue
        if role == "tool":
            parts.append(f"[tool result id={message.get('tool_call_id')}]\n{content}")
            continue
        if role == "user" and content.lstrip().startswith(f"<{CHECKPOINT_TAG}>"):
            parts.append(f"[previous-summary]\n{content}")
            continue
        parts.append(f"[{role}]\n{content}")
    return "\n\n".join(parts)


class CompactionService:
    """非破坏性历史压缩：生成 user 检查点、严格校验缩小、按完整请求预算触发。"""

    def __init__(
        self,
        *,
        log_store: ContextLogStore,
        model: ModelPort | None = None,
        token_threshold: int | None = None,
        keep_tail: int = 4,
        context_window_tokens: int = 128_000,
        output_reserve_tokens: int = 4096,
        threshold_ratio: float = 0.8,
    ) -> None:
        if context_window_tokens <= 0:
            raise ValueError("context_window_tokens must be positive")
        if output_reserve_tokens < 0:
            raise ValueError("output_reserve_tokens must be non-negative")
        if not 0.0 < float(threshold_ratio) <= 1.0:
            raise ValueError("threshold_ratio must be in (0, 1]")
        self.log_store = log_store
        self.model: ModelPort = model or NoModel()
        self.keep_tail = max(1, int(keep_tail))
        self.context_window_tokens = int(context_window_tokens)
        self.output_reserve_tokens = int(output_reserve_tokens)
        self.threshold_ratio = float(threshold_ratio)
        self._fixed_token_threshold = None if token_threshold is None else max(1, int(token_threshold))
        self.token_threshold = self._resolve_threshold()

    def _resolve_threshold(self) -> int:
        if self._fixed_token_threshold is not None:
            return self._fixed_token_threshold
        return max(1, math.floor(self.context_window_tokens * self.threshold_ratio) - self.output_reserve_tokens)

    def compact_if_needed(
        self,
        session_id: str,
        *,
        trigger: CompactionTrigger = "pressure",
        current_tokens: int | None = None,
    ) -> CompactionResult | None:
        if trigger == "pressure":
            if current_tokens is None:
                events = self.log_store.read_events(session_id)
                current_tokens = estimate_messages_tokens(project_derived_history(events))
            if int(current_tokens) < self.token_threshold:
                return None
        return self._compact_oldest(session_id, trigger=trigger)

    def compact_now(self, session_id: str) -> CompactionResult | None:
        return self._compact_oldest(session_id, trigger="manual")

    def compact_region(
        self,
        session_id: str,
        *,
        start_seq: int,
        end_seq: int,
        trigger: CompactionTrigger = "manual",
    ) -> CompactionResult | None:
        items = derive_history_items(self.log_store.read_events(session_id))
        target = [item for item in items if start_seq <= item.seq <= end_seq]
        if not target:
            return None
        first = items.index(target[0])
        last = items.index(target[-1])
        # Keep tool call/result pairs whole; return the smallest aligned group
        # containing the requested span.
        if first > 0 and target[0].message.get("role") == "tool":
            while first > 0 and items[first].message.get("role") == "tool":
                first -= 1
        if _is_tool_call_item(items[first]):
            while last + 1 < len(items) and items[last + 1].message.get("role") == "tool":
                last += 1
        return self._compact_items(session_id, items[first : last + 1], trigger=trigger)

    def _compact_oldest(self, session_id: str, *, trigger: CompactionTrigger) -> CompactionResult | None:
        items = derive_history_items(self.log_store.read_events(session_id))
        if len(items) <= self.keep_tail:
            return None
        cut = _balanced_cut(items, len(items) - self.keep_tail)
        if cut <= 0:
            return None
        return self._compact_items(session_id, items[:cut], trigger=trigger)

    def _compact_items(
        self,
        session_id: str,
        items: Sequence[HistoryItem],
        *,
        trigger: CompactionTrigger,
    ) -> CompactionResult | None:
        if not items:
            return None
        summary = self._summarize(items)
        if summary is None:
            return None
        summary = summary.strip()
        if not summary:
            return None
        checkpoint = _checkpoint_message(summary)
        before_tokens = estimate_messages_tokens([item.message for item in items])
        after_tokens = estimate_message_tokens(checkpoint)
        if after_tokens >= before_tokens:
            # A compaction that does not shrink the model-visible history is not
            # a compaction. Leave both the log and the projected surface intact.
            return None
        # If the oldest item is an existing checkpoint, its original covered
        # range starts earlier than the summary event's own seq. The new range
        # must inherit that start so the replacement checkpoint stays at the
        # front of the projected history.
        start_seq = min(item.seq if item.covers_from is None else item.covers_from for item in items)
        end_seq = items[-1].seq
        compacted_events = len(items)
        saved = before_tokens - after_tokens
        payload = {
            "trigger": trigger,
            "covered_start_seq": start_seq,
            "covered_end_seq": end_seq,
            "compacted_events": compacted_events,
            "tokens_before_est": before_tokens,
            "tokens_after_est": after_tokens,
        }
        self.log_store.append(session_id, "compaction/start", payload)
        self.log_store.append(session_id, "compaction/summary", {**payload, "summary": summary})
        self.log_store.append(session_id, "compaction/end", {**payload, "ok": True})
        return CompactionResult(
            session_id=session_id,
            trigger=trigger,
            covered_start_seq=start_seq,
            covered_end_seq=end_seq,
            summary_text=summary,
            saved_tokens_est=saved,
            compacted_events=compacted_events,
        )

    def _summarize(self, items: Sequence[HistoryItem]) -> str | None:
        """Ask the configured model for a summary; never silently truncate.

        DSH's basic backend fails cleanly when no summarizer is available. We do
        the same: without a real model call the history stays untouched, which is
        safer than replacing old context with a lossy "deterministic" snippet.
        """
        if isinstance(self.model, NoModel):
            return None
        body = _render_items_for_summary(items)
        try:
            reply = self.model.complete(
                system=(
                    "你是上下文压缩器。请将以下对话历史浓缩为保留关键实体、决策与未完成目标的简明摘要。"
                    "摘要必须比原文显著更短，且不得加入原文没有的事实。"
                ),
                prompt=body,
                temperature=0.0,
            )
        except (ModelUnavailable, RuntimeError, ValueError):
            return None
        text = (reply.text or "").strip()
        return text or None
