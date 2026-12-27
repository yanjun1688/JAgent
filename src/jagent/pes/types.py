"""PES 编排层的类型（D-PES-001..015）。

这里只放**数据**，不放判定。所有判定在 planning / commitment / execute 里，
且都是确定性代码。模型只产 PlanDraft 与 Summary 的文本字段。
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any

from .contracts import Step, ToolSpec


class Paradigm(StrEnum):
    """一个能力的计算范式。按任务匹配范式（淘宝原文的说法）。

    ``AGENT`` 是 F1 的扩展口：专业型子 Agent 将来作为一个能力插入，
    Planning 无需区分它与普通能力。
    """

    FLOW = "flow"  # 确定性工具序列，模型零参与（MVP 主力）
    BOUNDED = "bounded"  # 有界内循环，模型受 max_iterations 硬约束（预留）
    AGENT = "agent"  # 整个专业型子 Agent 作为一个能力（预留）
    RULES = "rules"  # 纯规则，零模型


@dataclass(frozen=True)
class Capability:
    """能力矩阵项 = Planning 的唯一可见面。

    Planning 只看到 ``planner_view()`` 的四个字段：name / when_to_use /
    input_schema / output_schema。工具名、命令模板、鉴权一律不下发。
    """

    name: str
    provider: str
    description: str
    when_to_use: str
    tools: tuple[str, ...]
    input_schema: dict[str, Any] = field(default_factory=dict)
    output_schema: dict[str, Any] = field(default_factory=dict)
    paradigm: str = Paradigm.FLOW.value
    side_effect: str = "none"
    max_iterations: int = 1
    #: 仅 paradigm=agent：子 Agent 的入口标识（MVP 不解析，只透传/留位）。
    entrypoint: str | None = None

    # ------------------------------------------------------------------ views --
    def planner_view(self) -> dict[str, Any]:
        """给 Planning LLM 的全部信息（四个字段，多一个都不给）。"""
        return {
            "name": self.name,
            "when_to_use": self.when_to_use,
            "input_schema": self.input_schema,
            "output_schema": self.output_schema,
        }

    # --------------------------------------------------------------- serde --
    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "provider": self.provider,
            "description": self.description,
            "when_to_use": self.when_to_use,
            "tools": list(self.tools),
            "input_schema": self.input_schema,
            "output_schema": self.output_schema,
            "paradigm": self.paradigm,
            "side_effect": self.side_effect,
            "max_iterations": self.max_iterations,
            "entrypoint": self.entrypoint,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Capability":
        return cls(
            name=str(data["name"]),
            provider=str(data.get("provider") or ""),
            description=str(data.get("description") or ""),
            when_to_use=str(data.get("when_to_use") or ""),
            tools=tuple(str(t) for t in (data.get("tools") or ())),
            input_schema=dict(data.get("input_schema") or {}),
            output_schema=dict(data.get("output_schema") or {}),
            paradigm=str(data.get("paradigm") or Paradigm.FLOW.value),
            side_effect=str(data.get("side_effect") or "none"),
            max_iterations=int(data.get("max_iterations") or 1),
            entrypoint=(str(data["entrypoint"]) if data.get("entrypoint") else None),
        )


@dataclass(frozen=True)
class TaskDraft:
    """计划里的一步：选哪个能力、填什么槽位、依赖谁。**不含工具细节。**"""

    key: str
    capability: str
    args: dict[str, Any] = field(default_factory=dict)
    depends_on: tuple[str, ...] = ()
    note: str = ""


@dataclass(frozen=True)
class PlanDraft:
    tasks: tuple[TaskDraft, ...]
    rationale: str = ""
    degraded: bool = False
    needs_more_epochs: bool = False


@dataclass(frozen=True)
class ClarifyRequest:
    """Planning 的第二个出口：输入不足时问一句，而不是瞎猜。"""

    question: str
    options: tuple[str, ...] = ()


@dataclass(frozen=True)
class PlanningResult:
    kind: str  # "plan" | "clarify" | "discover"
    plan: PlanDraft | None = None
    clarify: ClarifyRequest | None = None
    requested_capabilities: tuple[str, ...] = ()


@dataclass(frozen=True)
class FrozenPlan:
    """冻结的计划：展开成 V8 的 Step，并**快照**能力与工具契约。

    快照是必须的：能力支持运行时热更新，执行期若拿实时注册表去比旧计划，
    合法计划会被误判，或工具被换后静默执行错的东西（V8 的 tool_snapshot 同源）。
    """

    draft: PlanDraft
    steps: tuple[Step, ...]
    capability_snapshot: dict[str, Capability]
    tool_snapshot: tuple[ToolSpec, ...]
    tool_snapshot_hash: str
    version: int
    digest: str
    frozen_at: float

    def step_ids(self) -> tuple[str, ...]:
        return tuple(s.id for s in self.steps)

    def plan_dict(self) -> dict[str, Any]:
        from .contracts import Plan, plan_to_dict

        return plan_to_dict(Plan(steps=self.steps, version=self.version))

    def has_side_effect(self) -> bool:
        return any(cap.side_effect != "none" for cap in self.capability_snapshot.values())


def plan_digest(draft: PlanDraft) -> str:
    """计划指纹：同一 draft 必得同一 digest（回放与 AB 的键）。"""
    canonical = json.dumps(
        {
            "tasks": [
                {
                    "key": t.key,
                    "capability": t.capability,
                    "args": t.args,
                    "depends_on": list(t.depends_on),
                }
                for t in draft.tasks
            ],
            "rationale": draft.rationale,
        },
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        default=str,
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


class Decision(StrEnum):
    """承诺策略的一次裁决。"""

    RETRY = "retry"  # 瞬时错误，同参数重试
    REPAIR = "repair"  # 浅损伤：只重跑本步 + 下游
    REPLAN = "replan"  # 深损伤：整计划重写（≤max_revisions）
    ABANDON = "abandon"  # 放弃
    ESCALATE = "escalate"  # 升级人工（审批挂起）


@dataclass(frozen=True)
class CommitmentPolicy:
    """阈值承诺（arXiv:2611.19663）。

    没有一个固定策略永远最优；最优是按**损伤深度**的阈值决策。损伤深度依赖
    计划结构：全串行计划的容忍度约为 w 条并行链的 1/w，所以阈值必须乘并行度。
    """

    repair_threshold: float = 0.30
    max_revisions: int = 2
    max_retries_transient: int = 2
    #: 同一步"局部重跑"的次数上限；用尽后退化为 REPLAN，避免确定性失败无限重跑。
    max_repair_attempts: int = 1

    def threshold_for(self, parallelism: int) -> float:
        return self.repair_threshold * min(2.0, float(max(1, parallelism)))


@dataclass(frozen=True)
class Reason:
    """结论里的一条理由。``sourced`` 必须带 ref，``inferred`` 必须没有。"""

    text: str
    kind: str = "inferred"  # "sourced" | "inferred"
    ref: str | None = None  # "step:<key>" 或 "artifact:<id>"


@dataclass(frozen=True)
class DeliveryDocument:
    """随回复交付的文件正文；不交给模型复述，避免截断或改写原文。"""

    path: str
    content: str
    mime: str = "text/plain; charset=utf-8"
    language: str = "text"
    bytes: int = 0
    truncated: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "path": self.path,
            "content": self.content,
            "mime": self.mime,
            "language": self.language,
            "bytes": self.bytes,
            "truncated": self.truncated,
        }


@dataclass(frozen=True)
class Summary:
    conclusion: str
    reasons: tuple[Reason, ...] = ()
    generated_by: str = "template"  # "llm" | "template"
    fallback_reason: str = ""
    #: Summary 的作用域。Job Epoch 用 epoch_delta 表示只描述本轮，不是累计进度。
    scope: str = "request"
    #: 本次成功读取的完整文件正文（确定性交付，不经过模型复述）。
    documents: tuple[DeliveryDocument, ...] = ()

    def counts(self) -> tuple[int, int]:
        sourced = sum(1 for r in self.reasons if r.kind == "sourced" and r.ref)
        return sourced, len(self.reasons) - sourced
