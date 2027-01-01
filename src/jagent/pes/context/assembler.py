"""JAgent 的上下文装配：稳定 system 指令 + 追加式 user 运行时快照 + 预算驱动压缩。

借鉴 DSH 的核心思想，但保留 JAgent 自己的轻量事件模型：
- 静态系统提示词由有序 PromptSection 组成；
- 时间 / cwd / MCP 状态等运行时事实只以 user 角色快照追加到历史，不再修改 system；
- 同一份完整请求估算同时用于展示与压缩触发；
- 压缩后若旧快照被摘要遮蔽，会按当前事实重新追加一份 user 快照。
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from typing import Any

from .compaction import (
    RUNTIME_CONTEXT_KIND,
    CompactionService,
    latest_retained_runtime_sections,
    project_derived_history,
)
from .contributors import ContextContributor, RuntimeContextContributor, RuntimeContextItem
from .log_store import ContextLogStore
from .models import (
    AssembledContext,
    PromptSection,
    estimate_messages_tokens,
    estimate_tokens,
)
from .registry import PromptRegistry, render_prompt

_RUNTIME_CLOSE_TAG = re.compile(r"</system-reminder\s*>", re.IGNORECASE)
_CLEARED_RUNTIME_TEXT = (
    "<system-reminder>\n"
    "Current runtime context: none. Earlier runtime-context snapshots no longer apply.\n"
    "</system-reminder>"
)


class ContextAssembler:
    """对标 DSH assembleContextFor 的职责边界：组装本步上下文并返回派生消息。"""

    def __init__(
        self,
        *,
        log_store: ContextLogStore,
        registry: PromptRegistry | None = None,
        contributors: Sequence[ContextContributor] = (),
        runtime_contributors: Sequence[RuntimeContextContributor] = (),
        compaction: CompactionService | None = None,
    ) -> None:
        self.log_store = log_store
        self.registry = registry or PromptRegistry()
        self.contributors = list(contributors)
        self.runtime_contributors = list(runtime_contributors)
        self.compaction = compaction or CompactionService(log_store=log_store)

    @staticmethod
    def _runtime_sections(
        contributors: Sequence[RuntimeContextContributor],
        *,
        session_id: str,
        variables: Mapping[str, str],
        extra_runtime_context: Sequence[RuntimeContextItem],
    ) -> list[dict[str, str]]:
        items: list[RuntimeContextItem] = []
        for contributor in contributors:
            items.extend(contributor.contribute_runtime(session_id=session_id, variables=variables))
        items.extend(extra_runtime_context)
        ordered = sorted(items, key=lambda item: (item.order, item.name))
        by_name: dict[str, dict[str, str]] = {}
        for item in ordered:
            text = item.text.strip()
            if not text:
                continue
            by_name[item.name] = {"name": item.name, "text": text}
        return list(by_name.values())

    @staticmethod
    def _render_runtime_snapshot(sections: Sequence[Mapping[str, str]], *, replacing: bool) -> str:
        if not sections:
            return _CLEARED_RUNTIME_TEXT
        intro = (
            "The following information describes your current session. It replaces earlier versions "
            "of this context, including any retained in conversation summaries."
            if replacing
            else "The following information describes your current session:"
        )
        body = "\n\n".join(
            _RUNTIME_CLOSE_TAG.sub(lambda match: "<\\" + match.group(0)[1:], str(section.get("text") or ""))
            for section in sections
        )
        return f"<system-reminder>\n{intro}\n\n{body}\n</system-reminder>"

    def _ensure_runtime_snapshot(
        self,
        session_id: str,
        variables: Mapping[str, str],
        *,
        extra_runtime_context: Sequence[RuntimeContextItem] = (),
    ) -> Any:
        """Append a user-role snapshot only when the visible runtime facts changed."""
        sections = self._runtime_sections(
            self.runtime_contributors,
            session_id=session_id,
            variables=variables,
            extra_runtime_context=extra_runtime_context,
        )
        events = self.log_store.read_events(session_id)
        retained = latest_retained_runtime_sections(events)
        had_any_snapshot = any(event.kind == RUNTIME_CONTEXT_KIND for event in events)
        if retained is None:
            if not sections:
                return None
            replacing = had_any_snapshot  # true after a compaction hid the previous snapshot
        elif retained == sections:
            return None
        else:
            replacing = True
        text = self._render_runtime_snapshot(sections, replacing=replacing)
        return self.log_store.append(
            session_id,
            RUNTIME_CONTEXT_KIND,
            {"sections": sections, "text": text},
        )

    def refresh_runtime_context(
        self,
        session_id: str,
        *,
        variables: Mapping[str, str] | None = None,
        extra_runtime_context: Sequence[RuntimeContextItem] = (),
    ) -> Any:
        """Re-materialize runtime facts after a compaction hid the older snapshot."""
        return self._ensure_runtime_snapshot(
            session_id,
            dict(variables or {}),
            extra_runtime_context=extra_runtime_context,
        )

    @staticmethod
    def _request_total(system_tokens_est: int, derived: Sequence[Mapping[str, Any]], extra_tokens_est: int) -> int:
        return (
            system_tokens_est
            + estimate_messages_tokens([dict(message) for message in derived])
            + max(0, int(extra_tokens_est))
        )

    def assemble(
        self,
        *,
        session_id: str,
        purpose: str,
        variables: Mapping[str, str] | None = None,
        extra_sections: Sequence[PromptSection] = (),
        extra_runtime_context: Sequence[RuntimeContextItem] = (),
        request_extra_tokens_est: int = 0,
    ) -> AssembledContext:
        var_map = dict(variables or {})
        sections = list(self.registry.sections())
        for contributor in self.contributors:
            sections.extend(contributor.contribute(session_id=session_id, variables=var_map))
        sections.extend(extra_sections)
        rendered = render_prompt(sections, var_map)

        # 1) Materialize changed runtime facts as a user snapshot, never as system text.
        self._ensure_runtime_snapshot(session_id, var_map, extra_runtime_context=extra_runtime_context)
        events = self.log_store.read_events(session_id)
        derived = project_derived_history(events)

        # 2) One complete-request budget drives the pressure decision.
        total_tokens = self._request_total(rendered.total_tokens_est, derived, request_extra_tokens_est)
        compacted = self.compaction.compact_if_needed(session_id, trigger="pressure", current_tokens=total_tokens)
        if compacted is not None:
            # A summary may have covered the last runtime snapshot: restore the
            # current facts as a fresh user message and re-price the request.
            self._ensure_runtime_snapshot(session_id, var_map, extra_runtime_context=extra_runtime_context)
            events = self.log_store.read_events(session_id)
            derived = project_derived_history(events)
            total_tokens = self._request_total(rendered.total_tokens_est, derived, request_extra_tokens_est)

        compacted_cnt = sum(1 for event in events if event.kind == "compaction/summary")
        budget_limit = int(self.compaction.token_threshold)
        self.log_store.append(
            session_id,
            "request/header",
            {
                "purpose": purpose,
                "prefix_hash": rendered.prefix_hash,
                "total_tokens_est": total_tokens,
                "budget_limit_tokens": budget_limit,
            },
        )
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
                "budget_limit_tokens": budget_limit,
                "system_tokens_est": rendered.total_tokens_est,
                "request_extra_tokens_est": max(0, int(request_extra_tokens_est)),
                "context_window_tokens": self.compaction.context_window_tokens,
                "output_reserve_tokens": self.compaction.output_reserve_tokens,
                "threshold_ratio": self.compaction.threshold_ratio,
                "compacted_count": compacted_cnt,
                "sections": [item.to_dict() for item in rendered.breakdown],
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
            budget_limit_tokens=budget_limit,
        )

    def refresh_request_budget(self, session_id: str) -> int:
        """Re-price the pending request after an out-of-band overflow compaction.

        The normal path compacts before logging its request/context. An overflow
        retry compacts after the failed request was priced, so append a corrected
        request/context snapshot with the same inputs and the new derived history.
        """
        events = self.log_store.read_events(session_id)
        latest = next((event for event in reversed(events) if event.kind == "request/context"), None)
        derived = project_derived_history(events)
        if latest is None:
            return estimate_messages_tokens(derived)
        payload = dict(latest.payload)
        total_tokens = (
            int(payload.get("system_tokens_est") or 0)
            + estimate_messages_tokens(derived)
            + max(0, int(payload.get("request_extra_tokens_est") or 0))
        )
        payload["total_tokens_est"] = total_tokens
        payload["compacted_count"] = sum(1 for event in events if event.kind == "compaction/summary")
        payload["repriced_after_compaction"] = True
        self.log_store.append(session_id, "request/context", payload)
        return total_tokens

    def inspect_session(self, session_id: str) -> dict[str, Any]:
        events = self.log_store.read_events(session_id)
        req_contexts = [event for event in events if event.kind == "request/context"]
        latest = req_contexts[-1].payload if req_contexts else {}
        prefix_hashes = [
            str(event.payload.get("prefix_hash") or "") for event in req_contexts if event.payload.get("prefix_hash")
        ]
        derived = project_derived_history(events)
        total_tokens = int(latest.get("total_tokens_est") or 0)
        budget_limit = int(latest.get("budget_limit_tokens") or self.compaction.token_threshold)
        return {
            "session_id": session_id,
            "events_count": len(events),
            "requests_count": len(req_contexts),
            "compactions_count": sum(1 for event in events if event.kind == "compaction/summary"),
            "latest_prefix_hash": str(latest.get("prefix_hash") or ""),
            "unique_prefix_hashes": len(set(prefix_hashes)),
            "total_tokens_est": total_tokens,
            "budget_limit_tokens": budget_limit,
            "context_window_tokens": self.compaction.context_window_tokens,
            "output_reserve_tokens": self.compaction.output_reserve_tokens,
            "threshold_ratio": self.compaction.threshold_ratio,
            "over_budget": bool(latest) and total_tokens > budget_limit,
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
    extra_runtime_context: Sequence[RuntimeContextItem] = (),
    request_extra_tokens_est: int = 0,
) -> AssembledContext:
    """顶层装配入口（职责边界对标 dsh-agent assembleContextFor）。"""
    return assembler.assemble(
        session_id=session_id,
        purpose=purpose,
        variables=variables,
        extra_sections=extra_sections,
        extra_runtime_context=extra_runtime_context,
        request_extra_tokens_est=request_extra_tokens_est,
    )


def assemble_role_context(
    assembler: ContextAssembler,
    *,
    session_id: str,
    purpose: str,
    role_text: str,
    variables: Mapping[str, str] | None = None,
    order: int = 100,
    request_extra_tokens_est: int = 0,
) -> AssembledContext:
    return assemble_context_for(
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
        request_extra_tokens_est=request_extra_tokens_est,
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
    """若注入了 ContextAssembler 则取稳定 system prompt，否则退化为纯 role_text。"""
    if assembler is None:
        return role_text
    return assemble_role_context(
        assembler,
        session_id=session_id,
        purpose=purpose,
        role_text=role_text,
        variables=variables,
        order=order,
    ).system_prompt


def resolve_model_prompt(
    assembler: ContextAssembler | None,
    *,
    session_id: str,
    purpose: str,
    role_text: str,
    prompt_text: str,
    variables: Mapping[str, str] | None = None,
    order: int = 100,
) -> tuple[str, str]:
    """Return (stable system prompt, task prompt with derived runtime context).

    Single-shot callers (API Studio / Incident analysis) do not send derived chat
    history to ``model.complete``; they still receive the derived user-role
    snapshots (and any checkpoint) appended to their task prompt, matching the
    message list priced by the assembler budget.
    """
    if assembler is None:
        return role_text, prompt_text
    assembled = assemble_role_context(
        assembler,
        session_id=session_id,
        purpose=purpose,
        role_text=role_text,
        variables=variables,
        order=order,
        request_extra_tokens_est=estimate_tokens(prompt_text),
    )
    context_parts = [str(message.get("content") or "") for message in assembled.derived_messages]
    context_parts = [part for part in context_parts if part.strip()]
    final_prompt = prompt_text
    if context_parts:
        final_prompt = prompt_text.rstrip() + "\n\n" + "\n\n".join(context_parts)
    return assembled.system_prompt, final_prompt
