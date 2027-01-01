"""Tool-layer pre/post hooks.

Pre hooks run before a tool handler and may block or rewrite arguments.
Post hooks run after the handler + post_verify and may observe or rewrite the
result returned to the model.  Both are fail-closed: a raising hook blocks the
call (pre) or turns the result into a verification failure (post).
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any


@dataclass
class ToolCallContext:
    """Per-call mutable context shared by hooks and the registry."""

    session_id: str
    call_id: str
    tool_name: str
    args: dict[str, Any]
    user_message: str = ""


@dataclass(frozen=True)
class ToolHookDecision:
    """Returned by a pre hook: continue, block with reason, or rewrite args."""

    allow: bool = True
    reason: str = ""
    updated_args: Mapping[str, Any] | None = None


PreToolHook = Callable[[ToolCallContext], ToolHookDecision | None]
PostToolHook = Callable[[ToolCallContext, Mapping[str, Any]], Mapping[str, Any] | None]
