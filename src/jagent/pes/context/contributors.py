"""JAgent 的提示词贡献者与运行时上下文快照来源。

借鉴 DSH 的分层：系统提示词段（PromptSection）承载稳定指令；时间、工作目录、
MCP 在线状态等运行时事实通过 RuntimeContextItem 以持久 user 快照追加到历史。
"""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Protocol

from .models import PromptSection


class ContextContributor(Protocol):
    """辅助上下文注入源：按请求提供额外 PromptSection，不控制装配主循环。"""

    def contribute(self, *, session_id: str, variables: Mapping[str, str]) -> list[PromptSection]: ...


@dataclass(frozen=True)
class RuntimeContextItem:
    """一项运行时事实，只进入追加式 user 快照，不进入 system prompt。"""

    name: str
    text: str
    order: int = 1000


class RuntimeContextContributor(Protocol):
    """提供运行时事实快照的来源（时间、cwd、MCP 状态等）。"""

    def contribute_runtime(self, *, session_id: str, variables: Mapping[str, str]) -> list[RuntimeContextItem]: ...


class StaticBlockContributor:
    """静态文本块注入源（固定 order，参与稳定前缀）。"""

    def __init__(self, *, name: str, order: int, text: str) -> None:
        self.name = name
        self.order = order
        self.text = text

    def contribute(self, *, session_id: str, variables: Mapping[str, str]) -> list[PromptSection]:
        if not self.text.strip():
            return []
        return [PromptSection(name=self.name, order=self.order, template=self.text, is_dynamic=False)]


class AgentInstructionsContributor:
    """加载工作区 AGENTS.md 指令（稳定指令，保留在 system 段）。"""

    def __init__(self, *, workspace: str | Path, byte_budget: int = 4096) -> None:
        self.workspace = Path(workspace)
        self.byte_budget = max(64, int(byte_budget))

    def contribute(self, *, session_id: str, variables: Mapping[str, str]) -> list[PromptSection]:
        path = self.workspace / "AGENTS.md"
        if not path.is_file():
            return []
        try:
            raw = path.read_text(encoding="utf-8", errors="replace").strip()
        except OSError:
            return []
        if not raw:
            return []
        encoded = raw.encode("utf-8")
        if len(encoded) > self.byte_budget:
            clipped = encoded[: self.byte_budget].decode("utf-8", errors="ignore").rstrip()
            raw = f"{clipped}\n...[truncated by byte_budget={self.byte_budget}]"
        return [PromptSection(name="workspace:agents_md", order=500, template=raw, is_dynamic=False, interpolate=False)]


class WorkingDirectoryContributor:
    """把当前工作目录作为运行时 user 快照，而不是塞进 system prompt。"""

    def __init__(self, workspace: str | Path) -> None:
        self.workspace = Path(workspace)

    def contribute_runtime(self, *, session_id: str, variables: Mapping[str, str]) -> list[RuntimeContextItem]:
        path_text = json.dumps(str(self.workspace), ensure_ascii=False)
        return [RuntimeContextItem(name="working-directory", order=100, text=f"Current working directory: {path_text}")]


class TimeContextContributor:
    """时间快照：追加式 user 上下文，并按刷新间隔节流，避免每次破坏前缀缓存。"""

    def __init__(
        self,
        *,
        refresh_interval_s: float = 600.0,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        if refresh_interval_s < 0:
            raise ValueError("refresh_interval_s must be non-negative")
        self.refresh_interval_s = float(refresh_interval_s)
        self._clock = clock or (lambda: datetime.now(UTC))
        self._last: dict[str, tuple[datetime, str]] = {}

    def contribute_runtime(self, *, session_id: str, variables: Mapping[str, str]) -> list[RuntimeContextItem]:
        now = self._clock()
        if now.tzinfo is None:
            now = now.replace(tzinfo=UTC)
        now = now.astimezone(UTC)
        previous = self._last.get(session_id)
        if previous is not None and (now - previous[0]).total_seconds() < self.refresh_interval_s:
            # 节流窗口内重复返回同一段文本，装配器据此判断“快照未变化”。
            text = previous[1]
        else:
            text = f"Current UTC time: {now.strftime('%Y-%m-%dT%H:%M:%SZ')}"
            self._last[session_id] = (now, text)
        return [RuntimeContextItem(name="time-context", order=1000, text=text)]
