"""JAgent v8 · LLM 版规划器（模块化单体的编排 facade）。

模型只负责**起草**，不负责**判定**；五种 mode 的合法性由本地代码校验：

* ``steps``：工具合同 + 依赖 + 参数 + 后置条件；
* ``clarify`` / ``reply`` / ``advice`` / ``memory``：各自的形状校验；
* 任何一条不过就抛 ``PlanDraftError``（带违规清单 ``issues``），不返回半成品；
* 重试只在 Session，本层不循环；``ModelUnavailable`` 包成 ``outage=True``。

内部职责已拆到 ``jagent.agent.planning``：prompt 组装、mode 解析、计划构建、
工具选择。本文件只保留编排与对外契约，避免继续膨胀成 God Object。
"""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path
from typing import Any, cast

from ..config import Config, load_config
from ..contracts import IntentDecision, Plan, PlannerDraft, Slot, ToolSpec
from ..harness.plancheck import PlanIssue, check_plan, first_message
from ..ports import ModelPort, ModelUnavailable
from .planning.modes import ModeParser
from .planning.plan_builder import PlanBuilder
from .planning.prompting import PromptBuilder
from .planning.tool_selector import ToolSelector
from .planning.types import PlanDraftError, PromptContext
from .planning.util import _index, _spec_from_descriptor

__all__ = ["LLMPlanner", "PlanDraftError", "PromptContext"]


class LLMPlanner:
    """``PlannerPort`` 的模型实现（编排层）。

    ``draft_capable`` 为真：除 Plan 外还能产出 Clarify/Reply/Advice/Memory 草稿，
    Session 据此决定要不要跳过静态槽位表、把澄清权交给模型。

    构造后视为不可变：内部模块在 ``__init__`` 时绑定 model/config/max_steps；
    运行期替换这些属性不会同步到 selector/prompt/builder（当前没有这种用法）。
    """

    draft_capable = True

    def __init__(
        self,
        model: ModelPort,
        registry: Any,
        *,
        max_steps: int = 8,
        select_threshold: int = 8,
        max_selected: int = 6,
        config: Config | None = None,
        skills_root: Path | None = None,
        standards_root: Path | None = None,
    ) -> None:
        self._model = model
        self._registry = registry
        #: 两段提示词都是数据：config/prompts/planner.md 与 planner_select.md。
        self._config = config if config is not None else load_config()
        self._system = self._config.prompts["planner"]
        self._select_system = self._config.prompts["planner_select"]
        self._max_steps = max(1, int(max_steps))
        self._selector = ToolSelector(
            model,
            select_threshold=select_threshold,
            max_selected=max_selected,
            system=self._select_system,
        )
        self._builder = PlanBuilder(registry, max_steps=self._max_steps)
        self._parser = ModeParser()
        self._prompt = PromptBuilder(
            self._config,
            max_steps=self._max_steps,
            skills_root=skills_root,
            standards_root=standards_root,
        )

    def _select_tools(self, *, text: str, tools: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """兼容旧私有入口：委托给 ``ToolSelector``。"""
        return self._selector.select(text=text, tools=tools)

    def _validate_plan(self, plan: Plan, descriptors: list[dict[str, Any]]) -> list[PlanIssue]:
        """草稿自检：不是门，只决定这一稿能不能返回给 Session。

        specs 以 registry 为准；测试/裁剪场景里 descriptor 可能还没进 registry，
        用 descriptor 的 `observations` 补一份只读视图，避免把"本次可见的工具"误判成未知工具。
        """
        specs: dict[str, ToolSpec] = {name: self._registry.get(name) for name in self._registry.names()}
        for descriptor in descriptors:
            name = descriptor.get("name")
            if not name or name in specs:
                continue
            specs[name] = _spec_from_descriptor(descriptor)
        return check_plan(plan, specs, max_steps=self._max_steps)

    def plan(  # noqa: C901 - 预存复杂度热点（架构审计 §3 P1-1 God Object），待专项重构；门禁仍拦截新增热点
        self,
        *,
        decision: IntentDecision,
        slots: dict[str, Slot],
        tools: list[dict[str, Any]],
        text: str = "",
        replan_of: Plan | None = None,
        failure: dict[str, Any] | None = None,
        evidence: dict[str, Any] | None = None,
        feedback: list[PlanIssue] | None = None,
        attempt: int = 1,
        turns: Sequence[str] = (),
        memory: Sequence[str] = (),
    ) -> PlannerDraft:
        """一次起草尝试 = 1 次起草调用；工具多时另计 1 次工具选择（独立阶段）。"""
        all_tools = list(tools or [])
        try:
            available = self._selector.select(text=text, tools=all_tools)
        except ModelUnavailable as exc:
            raise self._outage(exc) from exc
        descriptors = _index(available)
        problems: list[str] = [f"{issue.code}: {issue.detail}" for issue in (feedback or ())]
        prompt = self._prompt.build(
            PromptContext(
                decision=decision,
                slots=slots,
                tools=available,
                text=text,
                replan_of=replan_of,
                failure=failure,
                problems=problems,
                attempt=attempt,
                evidence=evidence,
                turns=turns,
                memory=memory,
            )
        )
        try:
            reply = self._model.complete(system=self._system, prompt=prompt, temperature=0.0)
        except ModelUnavailable as exc:
            # 不重试：没有模型时重试只是徒劳。原因保留在 message 与 __cause__ 里。
            raise self._outage(exc) from exc

        raw = str(getattr(reply, "text", "") or "")
        parsed, problems = self._parser.parse_mode(raw)
        if parsed is None:
            raise self._draft_error(problems, raw)
        # 已有证据时只允许收尾（advice/reply）；再出 steps 就是没听约束，
        # 立刻失败，调用方会退回普通收尾。
        if evidence is not None and parsed[0] == "steps":
            raise self._draft_error(["已有证据时只允许 advice/reply 模式，模型却输出了 steps"], raw)

        kind, payload = parsed
        if kind == "steps":
            records, problems = self._builder.inspect_steps(payload["steps"], descriptors, decision)
            if problems:
                raise self._draft_error(problems, raw)
            plan = self._builder.build(
                records,
                descriptors,
                then=payload.get("then"),
                evidence_requires=payload.get("evidence_requires"),
            )
            try:
                plan.order()  # 最后一道兜底：真成环就拒绝，不放行
            except ValueError as exc:
                raise self._draft_error([f"depends_on 成环：{exc}"], raw) from exc
            issues = self._validate_plan(plan, available)
            if issues:
                raise PlanDraftError(
                    f"计划草稿未通过本地校验：{first_message(issues)}",
                    raw,
                    issues=issues,
                    plan=plan,
                )
            return plan

        draft: PlannerDraft | None
        if kind == "clarify":
            draft, problems = self._parser.clarify_draft(payload)
        elif kind == "reply":
            draft, problems = self._parser.reply_draft(payload)
        elif kind == "memory":
            draft, problems = self._parser.memory_draft(payload)
        else:  # kind == "advice"
            draft, problems = self._parser.advice_draft(payload)
        if problems:
            raise self._draft_error(problems, raw)
        return cast(PlannerDraft, draft)

    @staticmethod
    def _outage(exc: ModelUnavailable) -> PlanDraftError:
        """模型层不可用：与「草稿不合格」分开，调用方不需要猜文案。"""
        return PlanDraftError(f"模型不可用：{exc}", outage=True)

    @staticmethod
    def _draft_error(problems: list[str], raw: str) -> PlanDraftError:
        """把本地校验的字符串清单包成 `PlanDraftError`，供 Session 直接消费。"""
        detail = "；".join(problems) or "模型没有给出可用输出"
        return PlanDraftError(
            f"计划草稿未通过本地校验：{detail}",
            raw,
            issues=[PlanIssue("INVALID_DRAFT", "", problem) for problem in problems],
        )
