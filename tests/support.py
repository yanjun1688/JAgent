"""测试共用替身。

两个桩把「路由」与「规划」从测试里解耦：

- `FixedRouter`：固定返回一个 IntentDecision，避免用例被 AskRouter 的
  「建议还是执行」问题截住（那是无模型降级路径的行为，不是被测对象）。
- `DraftPlanner`：`draft_capable` 的 planner 替身，按顺序吐出预置草稿
  （ClarifyDraft / ReplyDraft / AdviceDraft / Plan），用来测 Session 的分流。

`with_tool` 是测试侧的显式装配助手：返回一个新 registry，并把 holder 里持有
的组件重新绑定到该 registry；生产代码没有 add/replace 写入口。
"""

from __future__ import annotations

from typing import Any, Sequence

from jagent.contracts import IntentDecision, IntentType, PlannerDraft, ToolSpec
from jagent.harness.registry import ToolFn, ToolRegistry

__all__ = ["FixedRouter", "DraftPlanner", "with_tool"]


def with_tool(holder: Any, spec: ToolSpec, fn: ToolFn) -> ToolRegistry:
    """在测试 holder 上装配一个工具，返回新 registry 并重新绑定组件引用。"""
    if isinstance(holder, ToolRegistry):
        return holder.with_bundle(spec, fn)
    registry = holder.registry.with_bundle(spec, fn)
    holder.registry = registry
    if hasattr(holder, "shared"):
        holder.shared.registry = registry
    for name in ("executor", "runner", "session"):
        component = getattr(holder, name, None)
        if component is not None and hasattr(component, "registry"):
            component.registry = registry
    for stack in getattr(holder, "stacks", {}).values():
        for name in ("executor", "runner", "session"):
            component = getattr(stack, name, None)
            if component is not None and hasattr(component, "registry"):
                component.registry = registry
    return registry


class FixedRouter:
    """固定决策的路由桩：同一个输入永远同一个决策。"""

    def __init__(
        self,
        intent: IntentType = IntentType.EXECUTE,
        confidence: float = 0.9,
    ) -> None:
        self._decision = IntentDecision(type=intent, confidence=confidence, reason="fixed_router")

    def route(
        self,
        *,
        text: str,
        slots: dict | None = None,
        turns: Sequence[str] = (),
        memory: Sequence[str] = (),
    ) -> IntentDecision:
        return self._decision


class DraftPlanner:
    """按顺序返回预置草稿的 planner 替身；用尽后重复最后一个。"""

    draft_capable = True

    def __init__(self, drafts: Sequence[PlannerDraft]) -> None:
        self._drafts = list(drafts)
        self.calls = 0

    def plan(self, **kwargs: Any) -> PlannerDraft:
        index = min(self.calls, len(self._drafts) - 1)
        self.calls += 1
        return self._drafts[index]
