"""DSH（DeepSeek Harness）对齐的上下文管理子系统。"""

from .assembler import ContextAssembler, assemble_context_for
from .compaction import CompactionService, project_derived_history
from .contributors import (
    AgentInstructionsContributor,
    ContextContributor,
    StaticBlockContributor,
    TimeContextContributor,
)
from .log_store import ContextLogStore
from .models import (
    AssembledContext,
    CompactionResult,
    CompactionTrigger,
    ContextEvent,
    PromptSection,
    SectionBreakdown,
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
    "SectionBreakdown",
    "StaticBlockContributor",
    "TimeContextContributor",
    "assemble_context_for",
    "estimate_tokens",
    "project_derived_history",
    "render_prompt",
]
