"""JAgent 的上下文管理（借鉴 DSH 的事件投影、稳定前缀、user 快照与压缩思想）。"""

from .assembler import (
    ContextAssembler,
    assemble_context_for,
    assemble_role_context,
    resolve_model_prompt,
    resolve_system_prompt,
)
from .compaction import CompactionService, project_derived_history
from .contributors import (
    AgentInstructionsContributor,
    ContextContributor,
    RuntimeContextContributor,
    RuntimeContextItem,
    StaticBlockContributor,
    TimeContextContributor,
    WorkingDirectoryContributor,
)
from .log_store import ContextLogStore
from .models import (
    AssembledContext,
    CompactionResult,
    CompactionTrigger,
    ContextEvent,
    PromptSection,
    SectionBreakdown,
    estimate_message_tokens,
    estimate_messages_tokens,
    estimate_tokens,
)
from .registry import PromptRegistry, render_prompt

__all__ = [
    "AgentInstructionsContributor",
    "AssembledContext",
    "CompactionResult",
    "CompactionService",
    "CompactionTrigger",
    "ContextAssembler",
    "ContextContributor",
    "ContextEvent",
    "ContextLogStore",
    "PromptRegistry",
    "PromptSection",
    "RuntimeContextContributor",
    "RuntimeContextItem",
    "SectionBreakdown",
    "StaticBlockContributor",
    "TimeContextContributor",
    "WorkingDirectoryContributor",
    "assemble_role_context",
    "assemble_context_for",
    "estimate_message_tokens",
    "estimate_messages_tokens",
    "estimate_tokens",
    "project_derived_history",
    "render_prompt",
    "resolve_model_prompt",
    "resolve_system_prompt",
]
