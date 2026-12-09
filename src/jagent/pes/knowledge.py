"""知识 = 能力清单。

PES 的"知识"不是知识库，而是**这个 Agent 会什么**：能力矩阵就是它的知识面。
一章 = 一个 Provider（local / 某个 MCP 服务 / 外置目录 / 子 Agent），
一章的内容 = 该 Provider 下每个能力的用途、槽位、产出。

`coverage` 用一次运行用过的能力与全量能力做差：`unexplored` 就是"从没被用过"的能力。
"""

from __future__ import annotations

from typing import Any

from .capability import CapabilityCatalog
from .contracts import EventType
from .types import Capability


def _provider_label(provider: str) -> str:
    return provider or "unknown"


def chapters(catalog: CapabilityCatalog) -> list[str]:
    """章名 = Provider 名（排序稳定，前端每章一次请求）。"""
    return sorted({_provider_label(cap.provider) for cap in catalog.all()})


def index_markdown(catalog: CapabilityCatalog) -> str:
    """`GET /api/knowledge` 的 `index`：一页概览。"""
    caps = catalog.all()
    by_provider: dict[str, list[Capability]] = {}
    for cap in caps:
        by_provider.setdefault(_provider_label(cap.provider), []).append(cap)
    lines = [
        "# 能力清单",
        "",
        f"Agent 现在会 **{len(caps)}** 个能力，分布在 **{len(by_provider)}** 个来源里。",
        "",
        "| 来源 | 能力数 | 说明 |",
        "|---|---:|---|",
    ]
    for provider in sorted(by_provider):
        lines.append(f"| {provider} | {len(by_provider[provider])} | 见章节 `{provider}` |")
    lines.extend(
        [
            "",
            "## 怎么读",
            "",
            "- 一章 = 一个能力来源；章节里的每条 = 一个能力的用途与槽位；",
            "- 能力是 Planning 唯一看得见的东西：它看不到工具名，只看到用途与输入输出；",
            "- 想加能力：内置工具走 Provider，外置走 `data/pes/providers/<n>/capabilities.toml`。",
        ]
    )
    return "\n".join(lines)


def chapter_markdown(catalog: CapabilityCatalog, chapter: str) -> str:
    """一章 = 一个 Provider 下的所有能力。"""
    caps = sorted((cap for cap in catalog.all() if _provider_label(cap.provider) == chapter), key=lambda c: c.name)
    if not caps:
        return f"# {chapter}\n\n（该来源下没有能力。）\n"
    lines = [f"# {chapter}", "", f"共 {len(caps)} 个能力。", ""]
    for cap in caps:
        lines.append(f"## `{cap.name}`")
        lines.extend(["", cap.when_to_use or cap.description or "（无说明）", ""])
        rows = []
        if cap.paradigm:
            rows.append(f"- 范式：`{cap.paradigm}`")
        if cap.side_effect and cap.side_effect != "none":
            note = "（不可逆，需人工审批）" if cap.side_effect == "irreversible" else ""
            rows.append(f"- 副作用：`{cap.side_effect}`{note}")
        props = (cap.input_schema.get("properties") or {}) if isinstance(cap.input_schema, dict) else {}
        required = set(cap.input_schema.get("required") or ()) if isinstance(cap.input_schema, dict) else set()
        if props:
            slots = ", ".join(f"`{name}`{'(必填)' if name in required else ''}" for name in props)
            rows.append(f"- 槽位：{slots}")
        outputs = (cap.output_schema.get("properties") or {}) if isinstance(cap.output_schema, dict) else {}
        if outputs:
            rows.append(f"- 产出：{', '.join(f'`{name}`' for name in outputs)}")
        lines.extend(rows)
        lines.append("")
    return "\n".join(lines)


def coverage(catalog: CapabilityCatalog, events: list[Any]) -> dict[str, list[str]]:
    """`known` 全量能力、`touched` 该运行实际用到的、`unexplored` 差集。"""
    known = sorted(cap.name for cap in catalog.all())
    touched: set[str] = set()
    for event in events:
        if event.type not in (EventType.PLAN_FROZEN, EventType.PLAN_REVISED):
            continue
        snapshot = event.payload.get("capability_snapshot") or {}
        if isinstance(snapshot, dict):
            touched.update(str(name) for name in snapshot)
    return {
        "known": known,
        "touched": sorted(touched),
        "unexplored": sorted(set(known) - touched),
    }
