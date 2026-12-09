"""端口（Protocol）：`pes/` 与模型适配之间唯一的接触面。

PES 只需要模型端口：测试用 `ScriptedModel`/`ReplayModel` 实现它，生产用
OpenAI 兼容适配器实现它，双方互不知道对方存在。

V8 的 `RouterPort` / `PlannerPort` / `RepairerPort` / `ProposePort` 已随 V8
编排层归档到 `legacy/v8/`：PES 的 Planning 直接产出 `PlanDraft`，不需要
"意图路由 / 计划器 / 修复器 / 建议合成" 这四层。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Protocol


@dataclass
class ModelReply:
    """一次模型调用的结果。text 是原始输出，解析交给调用方。"""

    text: str
    tokens_in: int = 0
    tokens_out: int = 0
    raw: dict[str, Any] = field(default_factory=dict)


class ModelUnavailable(RuntimeError):  # noqa: N818 - 名字按语义取，不按 lint 后缀
    """没有接模型，或当前处于重放模式（重放期间禁止任何模型调用）。"""


class ModelPort(Protocol):
    def complete(self, *, system: str, prompt: str, temperature: float = 0.0) -> ModelReply: ...


class NoModel:
    """没接模型：任何调用都立刻失败。默认装配就是它。"""

    def complete(self, *, system: str = "", prompt: str = "", temperature: float = 0.0) -> ModelReply:
        raise ModelUnavailable("no model configured")
