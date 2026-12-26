"""端口（Protocol）：`pes/` 与模型适配之间唯一的接触面。

PES 只需要模型端口：测试用 `ScriptedModel` 实现它，生产用
OpenAI 兼容适配器实现它，双方互不知道对方存在。
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Literal, Protocol, runtime_checkable

ThinkingMode = Literal["inherit", "enabled", "disabled"]
VALID_THINKING_MODES: frozenset[str] = frozenset({"inherit", "enabled", "disabled"})


@dataclass(frozen=True)
class ToolCall:
    """一次原生 Function Calling 工具调用请求。"""

    id: str
    name: str
    arguments: str


@dataclass
class ModelReply:
    """一次模型调用的结果。text 是原始输出，解析交给调用方。"""

    text: str
    tokens_in: int = 0
    tokens_out: int = 0
    tokens_cached: int = 0
    tool_calls: tuple[ToolCall, ...] = ()
    reasoning_content: str = ""
    raw: dict[str, Any] = field(default_factory=dict)


class ModelUnavailable(RuntimeError):  # noqa: N818 - 名字按语义取，不按 lint 后缀
    """没有接模型，或当前处于重放模式（重放期间禁止任何模型调用）。"""


class ModelPort(Protocol):
    def complete(
        self,
        *,
        system: str,
        prompt: str,
        temperature: float = 0.0,
        thinking: ThinkingMode = "inherit",
    ) -> ModelReply: ...


@runtime_checkable
class ToolCallingModelPort(Protocol):
    def complete_messages(
        self,
        *,
        messages: Sequence[Mapping[str, Any]],
        tools: Sequence[Mapping[str, Any]] | None = None,
        tool_choice: str | Mapping[str, Any] | None = None,
        temperature: float = 0.0,
        thinking: ThinkingMode = "inherit",
    ) -> ModelReply: ...


class NoModel:
    """没接模型：任何调用都立刻失败。默认装配就是它。"""

    def complete(
        self,
        *,
        system: str = "",
        prompt: str = "",
        temperature: float = 0.0,
        thinking: ThinkingMode = "inherit",
    ) -> ModelReply:
        raise ModelUnavailable("no model configured")
