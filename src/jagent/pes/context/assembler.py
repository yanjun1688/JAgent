"""DSH 上下文装配瀑布流（assembleContextFor）与观测投影。"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from .compaction import CompactionService, project_derived_history
from .contributors import ContextContributor
from .log_store import ContextLogStore
from .models import AssembledContext, PromptSection, estimate_tokens
from .registry import PromptRegistry, render_prompt


class ContextAssembler:
    """对齐 dsh-agent 的 assembleContextFor：合并分段、注入源、压缩与日志审计。"""

    def __init__(
        self,
        *,
        log_store: ContextLogStore,
        registry: PromptRegistry | None = None,
        contributors: Sequence[ContextContributor] = (),
        compaction: CompactionService | None = None,
    ) -> None:
        self.log_store = log_store
        self.registry = registry or PromptRegistry()
        self.contributors = list(contributors)
        self.compaction = compaction or CompactionService(log_store=log_store)

    def assemble(
        self,
        *,
        session_id: str,
        purpose: str,
        variables: Mapping[str, str] | None = None,
        extra_sections: Sequence[PromptSection] = (),
    ) -> AssembledContext:
        var_map = dict(variables or {})
        self.compaction.compact_if_needed(session_id, trigger="pressure")

        sections = list(self.registry.sections())
        for contrib in self.contributors:
            sections.extend(contrib.contribute(session_id=session_id, variables=var_map))
        sections.extend(extra_sections)

        rendered = render_prompt(sections, var_map)
        events = self.log_store.read_events(session_id)
        derived = project_derived_history(events)
        compacted_cnt = sum(1 for e in events if e.kind == "compaction/summary")
        total_tokens = rendered.total_tokens_est + sum(estimate_tokens(m["content"]) for m in derived)

        self.log_store.append(session_id, "request/header", {"purpose": purpose, "prefix_hash": rendered.prefix_hash})
        self.log_store.append(
            session_id,
            "system/message",
            {"system_prompt": rendered.system_prompt, "prefix_hash": rendered.prefix_hash},
        )
        self.log_store.append(
            session_id,
            "request/context",
            {
                "purpose": purpose,
                "prefix_hash": rendered.prefix_hash,
                "total_tokens_est": total_tokens,
                "compacted_count": compacted_cnt,
                "sections": [b.to_dict() for b in rendered.breakdown],
            },
        )
        return AssembledContext(
            session_id=session_id,
            system_prompt=rendered.system_prompt,
            prefix_hash=rendered.prefix_hash,
            breakdown=rendered.breakdown,
            derived_messages=derived,
            total_tokens_est=total_tokens,
            compacted_count=compacted_cnt,
        )

    def inspect_session(self, session_id: str) -> dict[str, Any]:
        events = self.log_store.read_events(session_id)
        req_contexts = [e for e in events if e.kind == "request/context"]
        latest = req_contexts[-1].payload if req_contexts else {}
        prefix_hashes = [str(e.payload.get("prefix_hash") or "") for e in req_contexts if e.payload.get("prefix_hash")]
        derived = project_derived_history(events)
        return {
            "session_id": session_id,
            "events_count": len(events),
            "requests_count": len(req_contexts),
            "compactions_count": sum(1 for e in events if e.kind == "compaction/summary"),
            "latest_prefix_hash": str(latest.get("prefix_hash") or ""),
            "unique_prefix_hashes": len(set(prefix_hashes)),
            "total_tokens_est": int(latest.get("total_tokens_est") or 0),
            "sections": list(latest.get("sections") or []),
            "derived_messages_count": len(derived),
            "derived_preview": derived[-6:],
        }


def assemble_context_for(
    assembler: ContextAssembler,
    *,
    session_id: str,
    purpose: str,
    variables: Mapping[str, str] | None = None,
    extra_sections: Sequence[PromptSection] = (),
) -> AssembledContext:
    """顶层装配入口（对标 dsh-agent assembleContextFor）。"""
    return assembler.assemble(
        session_id=session_id,
        purpose=purpose,
        variables=variables,
        extra_sections=extra_sections,
    )


def resolve_system_prompt(
    assembler: ContextAssembler | None,
    *,
    session_id: str,
    purpose: str,
    role_text: str,
    variables: Mapping[str, str] | None = None,
    order: int = 100,
) -> str:
    """若注入了 ContextAssembler 则走 DSH 上下文装配与日志落盘，否则退化为纯 role_text。"""
    if assembler is None:
        return role_text
    assembled = assemble_context_for(
        assembler,
        session_id=session_id,
        purpose=purpose,
        variables=variables,
        extra_sections=(
            PromptSection(
                name=f"role:{purpose}",
                order=order,
                template=role_text,
                interpolate=bool(variables),
            ),
        ),
    )
    return assembled.system_prompt
