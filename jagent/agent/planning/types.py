"""Planner 的公共数据类型（内部模块）。"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from ...contracts import IntentDecision, Plan, Slot
from ...harness.plancheck import PlanIssue


@dataclass(frozen=True)
class PromptContext:
    """``PromptBuilder.build`` 的 11 个参数分组。

    只分组参数，prompt 内容一字不改：本对象在 ``plan()`` 组装一次，
    ``build`` 开头拆回局部变量，后续渲染逻辑与之前逐行相同。
    """

    decision: IntentDecision
    slots: dict[str, Slot]
    tools: list[dict[str, Any]]
    text: str
    replan_of: Plan | None
    failure: dict[str, Any] | None
    problems: list[str]
    attempt: int
    evidence: dict[str, Any] | None = None
    turns: Sequence[str] = ()
    memory: Sequence[str] = ()


class PlanDraftError(RuntimeError):
    """模型给的草稿过不了本地校验。

    `raw` 是本次原文，`issues` 是违规清单（Session 据此落 `plan.rejected`），
    `plan` 是已成型但未通过自检的计划。`outage=True` 表示失败来自模型层不可用，
    不是草稿质量问题。
    """

    def __init__(
        self,
        reason: str,
        raw: str = "",
        *,
        issues: list[PlanIssue] | None = None,
        plan: Plan | None = None,
        outage: bool = False,
    ) -> None:
        super().__init__(reason)
        self.reason = reason
        self.raw = raw
        self.issues = list(issues or ())
        self.plan = plan
        self.outage = outage
