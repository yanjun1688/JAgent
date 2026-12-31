"""DSH 非破坏性上下文压缩引擎（compaction/start + compaction/summary + 派生历史投影）。"""

from __future__ import annotations

from collections.abc import Sequence

from ..ports import ModelPort, ModelUnavailable, NoModel
from .log_store import ContextLogStore
from .models import CompactionResult, CompactionTrigger, ContextEvent, estimate_tokens


def _covered_ranges(events: Sequence[ContextEvent]) -> list[tuple[int, int, str]]:
    ranges: list[tuple[int, int, str]] = []
    for ev in events:
        if ev.kind == "compaction/summary":
            start = int(ev.payload.get("covered_start_seq") or 0)
            end = int(ev.payload.get("covered_end_seq") or 0)
            summary = str(ev.payload.get("summary") or "")
            if start > 0 and end >= start and summary:
                ranges.append((start, end, summary))
    return ranges


def project_derived_history(events: Sequence[ContextEvent]) -> list[dict[str, str]]:
    """从 Append-Only 事件流投影当前活跃消息（被压缩区间以摘要锚点替代）。"""
    ranges = _covered_ranges(events)
    messages: list[dict[str, str]] = []
    emitted_ranges: set[tuple[int, int]] = set()
    for ev in events:
        if ev.kind not in ("turn/user", "turn/assistant"):
            continue
        covering = next((r for r in ranges if r[0] <= ev.seq <= r[1]), None)
        if covering is not None:
            key = (covering[0], covering[1])
            if key not in emitted_ranges:
                emitted_ranges.add(key)
                messages.append({"role": "system", "content": f"[历史上下文摘要]\n{covering[2]}"})
            continue
        role = "user" if ev.kind == "turn/user" else "assistant"
        messages.append({"role": role, "content": str(ev.payload.get("content") or "")})
    return messages


def _deterministic_summary(turn_events: Sequence[ContextEvent]) -> str:
    snippets = [
        f"[{ev.kind.removeprefix('turn/')}] {str(ev.payload.get('content') or '')[:120]}" for ev in turn_events[:6]
    ]
    return f"确定性摘要（压缩 {len(turn_events)} 条历史消息）：\n" + "\n".join(snippets)


class CompactionService:
    """对标 dsh-compaction：非破坏性日志压缩（支持自动压力触发与手动 /compact）。"""

    def __init__(
        self,
        *,
        log_store: ContextLogStore,
        model: ModelPort | None = None,
        token_threshold: int = 6000,
        keep_tail: int = 4,
    ) -> None:
        self.log_store = log_store
        self.model: ModelPort = model or NoModel()
        self.token_threshold = max(50, int(token_threshold))
        self.keep_tail = max(1, int(keep_tail))

    def compact_if_needed(self, session_id: str, *, trigger: CompactionTrigger = "pressure") -> CompactionResult | None:
        events = self.log_store.read_events(session_id)
        derived = project_derived_history(events)
        total_tokens = sum(estimate_tokens(m["content"]) for m in derived)
        if trigger == "pressure" and total_tokens < self.token_threshold:
            return None
        return self._compact_tail_protected(session_id, events, trigger=trigger)

    def compact_now(self, session_id: str) -> CompactionResult | None:
        events = self.log_store.read_events(session_id)
        return self._compact_tail_protected(session_id, events, trigger="manual")

    def compact_region(
        self,
        session_id: str,
        *,
        start_seq: int,
        end_seq: int,
        trigger: CompactionTrigger = "manual",
    ) -> CompactionResult | None:
        events = self.log_store.read_events(session_id)
        target = [e for e in events if e.kind in ("turn/user", "turn/assistant") and start_seq <= e.seq <= end_seq]
        if not target:
            return None
        before_tokens = sum(estimate_tokens(str(e.payload.get("content") or "")) for e in target)
        self.log_store.append(
            session_id, "compaction/start", {"trigger": trigger, "start_seq": start_seq, "end_seq": end_seq}
        )
        summary = self._summarize(target)
        self.log_store.append(
            session_id,
            "compaction/summary",
            {
                "trigger": trigger,
                "covered_start_seq": target[0].seq,
                "covered_end_seq": target[-1].seq,
                "summary": summary,
            },
        )
        saved = max(0, before_tokens - estimate_tokens(summary))
        return CompactionResult(
            session_id=session_id,
            trigger=trigger,
            covered_start_seq=target[0].seq,
            covered_end_seq=target[-1].seq,
            summary_text=summary,
            saved_tokens_est=saved,
        )

    def _compact_tail_protected(
        self, session_id: str, events: Sequence[ContextEvent], *, trigger: CompactionTrigger
    ) -> CompactionResult | None:
        covered = _covered_ranges(events)
        max_covered = max((r[1] for r in covered), default=0)
        uncovered_turns = [e for e in events if e.kind in ("turn/user", "turn/assistant") and e.seq > max_covered]
        if len(uncovered_turns) <= self.keep_tail:
            return None
        head = uncovered_turns[: -self.keep_tail]
        return self.compact_region(session_id, start_seq=head[0].seq, end_seq=head[-1].seq, trigger=trigger)

    def _summarize(self, turn_events: Sequence[ContextEvent]) -> str:
        if isinstance(self.model, NoModel):
            return _deterministic_summary(turn_events)
        body = "\n".join(f"{ev.kind}: {str(ev.payload.get('content') or '')[:500]}" for ev in turn_events)
        try:
            reply = self.model.complete(
                system="你是上下文压缩器。请将以下对话历史浓缩为保留关键实体、决策与未完成目标的简明摘要。",
                prompt=body,
                temperature=0.0,
            )
            text = (reply.text or "").strip()
            if text:
                return text[:1500]
        except (ModelUnavailable, RuntimeError, ValueError):
            pass
        return _deterministic_summary(turn_events)
