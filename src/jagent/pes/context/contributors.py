"""DSH 上下文辅助注入源（context/* 插件抽象）。"""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Protocol

from .models import PromptSection, utc_now


class ContextContributor(Protocol):
    """辅助上下文注入源：按请求提供额外 PromptSection，不控制装配主循环。"""

    def contribute(self, *, session_id: str, variables: Mapping[str, str]) -> list[PromptSection]: ...


class StaticBlockContributor:
    """静态文本块注入源（固定 order，参与 KV Prefix Hash）。"""

    def __init__(self, *, name: str, order: int, text: str) -> None:
        self.name = name
        self.order = order
        self.text = text

    def contribute(self, *, session_id: str, variables: Mapping[str, str]) -> list[PromptSection]:
        if not self.text.strip():
            return []
        return [PromptSection(name=self.name, order=self.order, template=self.text, is_dynamic=False)]


class AgentInstructionsContributor:
    """加载工作区 AGENTS.md 指南（强制字节预算，对标 dsh-agent-instructions）。"""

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


class TimeContextContributor:
    """时间上下文注入源（严格 is_dynamic=True 置于尾部，防止破坏 Prefix Cache）。"""

    def contribute(self, *, session_id: str, variables: Mapping[str, str]) -> list[PromptSection]:
        return [
            PromptSection(
                name="context:time",
                order=2000,
                template=f"Current UTC time: {utc_now()}",
                is_dynamic=True,
            )
        ]
