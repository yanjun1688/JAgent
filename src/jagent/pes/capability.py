"""能力矩阵：Provider 的聚合与对 Planning 的投影。"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from typing import Any

from .providers import CapabilityProvider, capability_name_for_tool
from .types import Capability

#: 始终向 Planning 暴露的核心能力来源：本地工具 + 两类子代理。外部能力按需选择。
_CORE_PROVIDERS = frozenset({"local", "subagent", "bounded"})


class CapabilityCatalog:
    """所有 Provider 的能力合集。

    只做三件事：聚合、查、投影给 Planning。**不做任何判定**。
    """

    def __init__(self, capabilities: Iterable[Capability] = ()) -> None:
        self._by_name: dict[str, Capability] = {}
        self._duplicates: list[str] = []
        for cap in capabilities:
            self.add(cap)

    # ---------------------------------------------------------------- build --
    def add(self, cap: Capability) -> None:
        """同名能力保留先注册的（内置优先，MCP 不覆盖内置）。"""
        if cap.name in self._by_name:
            self._duplicates.append(cap.name)
            return
        self._by_name[cap.name] = cap

    @classmethod
    def from_providers(cls, providers: Sequence[CapabilityProvider]) -> "CapabilityCatalog":
        catalog = cls()
        for provider in providers:
            for cap in provider.capabilities():
                catalog.add(cap)
        return catalog

    # ----------------------------------------------------------------- read --
    def __len__(self) -> int:
        return len(self._by_name)

    def __contains__(self, name: object) -> bool:
        return name in self._by_name

    def get(self, name: str) -> Capability:
        return self._by_name[name]

    def maybe(self, name: str) -> Capability | None:
        return self._by_name.get(name)

    def all(self) -> tuple[Capability, ...]:
        return tuple(self._by_name[name] for name in sorted(self._by_name))

    def snapshot(self) -> dict[str, Capability]:
        return dict(self._by_name)

    def duplicates(self) -> tuple[str, ...]:
        return tuple(self._duplicates)

    # ------------------------------------------------------------- planning --
    def expose(self) -> list[dict[str, Any]]:
        """给 Planning 的投影：**只有四个字段**，按 name 排序保证可复现。"""
        return [cap.planner_view() for cap in self.all()]

    def index_entries(self) -> tuple[dict[str, str], ...]:
        """给能力选择器的轻量索引：只有 name + when_to_use 摘要原文，按 name 排序。"""
        return tuple({"name": cap.name, "when_to_use": cap.when_to_use} for cap in self.all())

    def subset(self, names: Iterable[str]) -> "CapabilityCatalog":
        """按能力名构造子目录；未知名字显式抛 KeyError，不静默忽略。"""
        return CapabilityCatalog(self._by_name[name] for name in names)

    def core_names(self) -> tuple[str, ...]:
        """始终向 Planning 可见的核心能力名；当前为本地工具与两类子代理。"""
        return tuple(cap.name for cap in self.all() if cap.provider in _CORE_PROVIDERS)

    def by_tool(self, tool: str) -> Capability | None:
        for cap in self._by_name.values():
            if tool in cap.tools:
                return cap
        return None

    def canonical_name(self, name_or_tool: str) -> str:
        """容忍模型直接写工具名（`fs.write`）而不是能力名（`fs_write`）。"""
        if name_or_tool in self._by_name:
            return name_or_tool
        alias = capability_name_for_tool(name_or_tool)
        if alias in self._by_name:
            return alias
        return name_or_tool
