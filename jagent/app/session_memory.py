"""JAgent v8 · Session 的 L2 长期记忆职责簇（D-030）。

从 session.py 抽出：起草不是写入（M6-A），用户确认后才落 memory.md；
记忆中的事实要进建议必须由当前证据重新验证（「不信任自己的记忆」）。

只持有它真正需要的依赖（writer + 数据根），不回指 Session；需要会话状态时
由调用方以参数传入。这样这块职责可独立理解、独立测试。
"""

from __future__ import annotations

from datetime import date
from pathlib import Path

from ..contracts import EventType, IntentDecision, MemoryDraft
from ..harness.writer import Writer
from .outcome import TurnOutcome

#: D-030 L2：长期记忆四类。
_MEMORY_SECTIONS = ("user", "feedback", "project", "reference")
#: D-030 L2：确认/取消词（MVP 精确匹配）。
_MEMORY_CONFIRM_WORDS = frozenset({"确认", "确定", "好", "要", "记下"})
_MEMORY_CANCEL_WORDS = frozenset({"取消", "不要", "不用", "算了"})


class MemoryManager:
    def __init__(self, writer: Writer, root: Path | None) -> None:
        self.writer = writer
        self.root = root

    @staticmethod
    def is_confirm(text: str) -> bool:
        return text.strip() in _MEMORY_CONFIRM_WORDS

    @staticmethod
    def is_cancel(text: str) -> bool:
        return text.strip() in _MEMORY_CANCEL_WORDS

    def path(self) -> Path | None:
        if self.root is None:
            return None
        return self.root / "memory" / "memory.md"

    def lines(self) -> list[str]:
        """M7-A：人确认过的条目，逐行注入 router/planner。"""
        path = self.path()
        if path is None or not path.exists():
            return []
        return [line.strip() for line in path.read_text(encoding="utf-8").splitlines() if line.strip().startswith("- ")]

    def draft(self, draft: MemoryDraft, decision: IntentDecision, text: str) -> TurnOutcome:
        """M6-A：起草不是写入——落 memory.proposed，等用户确认。"""
        entries = [{"category": entry.category, "content": entry.content} for entry in draft.entries]
        self.writer.emit(
            EventType.MEMORY_PROPOSED,
            {"entries": entries, "source_text": (text or "")[:500]},
        )
        self.writer.emit(EventType.TURN_ENDED, {"outcome": "answered"})
        listing = "\n".join(
            f"  {index}. [{entry['category']}] {entry['content']}" for index, entry in enumerate(entries, 1)
        )
        return TurnOutcome(
            status="answered",
            text=f"我打算记下这几条：\n{listing}\n\n确认请回复「确认」，不记请回复「取消」。",
            decision=decision,
        )

    def confirm(self, pending: list[dict[str, str]], turn_no: int) -> TurnOutcome:
        self._append_file(pending, turn_no)
        self.writer.emit(
            EventType.MEMORY_RESOLVED,
            {"applied": True, "decision": "confirm", "entries": pending},
        )
        listing = "；".join(f"[{entry['category']}] {entry['content']}" for entry in pending)
        return TurnOutcome(status="answered", text=f"已记下 {len(pending)} 条：{listing}。")

    def cancel(self) -> TurnOutcome:
        self.writer.emit(EventType.MEMORY_RESOLVED, {"applied": False, "decision": "cancel"})
        return TurnOutcome(status="answered", text="好，这几条不记了。")

    def _append_file(self, entries: list[dict[str, str]], turn_no: int) -> None:
        """把确认过的条目写进 `<root>/memory/memory.md`（四类 section，人可编辑）。"""
        path = self.path()
        if path is None:
            return
        path.parent.mkdir(parents=True, exist_ok=True)
        sections: dict[str, list[str]] = {name: [] for name in _MEMORY_SECTIONS}
        if path.exists():
            current: str | None = None
            for line in path.read_text(encoding="utf-8").splitlines():
                stripped = line.strip()
                if stripped in sections:
                    current = stripped
                    continue
                if current and stripped:
                    sections[current].append(line)
        for entry in entries:
            sections.setdefault(entry["category"], []).append(
                f"- [{date.today().isoformat()}] {entry['content']}（来源：第 {turn_no} 轮对话）"
            )
        blocks = ["# JAgent 记忆（人确认过的条目；可手工编辑，注入时逐行读取）"]
        for name in _MEMORY_SECTIONS:
            blocks.append(f"## {name}")
            blocks.extend(sections[name] or ["（暂无）"])
        path.write_text("\n".join(blocks) + "\n", encoding="utf-8")
