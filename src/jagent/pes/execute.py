"""Execute：框架按拓扑顺序执行，模型不参与调度。

失败处置走**阈值承诺**（`CommitmentPolicy`）：瞬时重试、浅损伤局部重跑、
深损伤交回 pipeline 做一次有界 replan、确定性失败升级人工或放弃。

本模块只决定"要不要 replan"，不自己重写计划 —— 计划只有一条生命周期，
冻结/修订都在 `pipeline.py`。
"""

from __future__ import annotations

import threading
import time
import uuid
from dataclasses import dataclass, field

from ..contracts import (
    EventType,
    FailureClass,
    Step,
    StepOutcome,
    ToolSpec,
    VerifyOutcome,
    digest_of,
)
from ..harness.classify import classify
from ..harness.executor import Executor
from ..harness.registry import ToolRegistry
from ..harness.verify import Verifier
from ..harness.writer import Writer
from .planning import _topological
from .types import CommitmentPolicy, Decision, FrozenPlan

APPROVAL_TTL_S = 3600.0


@dataclass(frozen=True)
class Suspension:
    """一次审批挂起：恢复时凭 `approval_id` 回到这一步。"""

    approval_id: str
    step_id: str
    payload_hash: str


@dataclass(frozen=True)
class FailureInfo:
    step_id: str
    failure_class: str
    error_code: str | None
    damage: float
    threshold: float
    decision: str


@dataclass
class StepResult:
    step_id: str
    outcome: StepOutcome
    verify: VerifyOutcome
    failure: str | None = None
    decision: str | None = None


@dataclass
class ExecutionOutcome:
    results: dict[str, StepResult] = field(default_factory=dict)
    suspended: Suspension | None = None
    replan_for: FailureInfo | None = None
    failed: bool = False
    cancelled: bool = False
    reason: str = ""

    def passed_ids(self) -> tuple[str, ...]:
        return tuple(k for k, r in self.results.items() if r.outcome.ok and r.verify.passed)


class Execution:
    """拓扑执行器。无请求级字段：所有状态经参数进出（I4）。"""

    def __init__(
        self,
        *,
        executor: Executor,
        verifier: Verifier,
        registry: ToolRegistry,
        writer: Writer,
        policy: CommitmentPolicy,
        auto_approve: frozenset[str] = frozenset(),
        cancel: threading.Event | None = None,
    ) -> None:
        self.executor = executor
        self.verifier = verifier
        self.registry = registry
        self.writer = writer
        self.policy = policy
        self.auto_approve = auto_approve
        self._cancel = cancel

    # ------------------------------------------------------------------ api --
    def run(
        self,
        run_id: str,
        plan: FrozenPlan,
        *,
        already_passed: frozenset[str] = frozenset(),
        approved: frozenset[str] = frozenset(),
    ) -> ExecutionOutcome:
        outcome = ExecutionOutcome()
        order = self._order(plan)
        retries: dict[str, int] = {}

        for step in order:
            if step.id in already_passed:
                continue
            if self._cancelled():
                self._emit_cancel(run_id)
                outcome.cancelled = True
                outcome.reason = "cancelled"
                return outcome

            if step.id not in approved and self._needs_approval(step):
                outcome.suspended = self._request_approval(run_id, step)
                return outcome

            result = self._run_one(run_id, plan, step, retries, outcome)
            if result is None:  # 触发了 replan / abandon
                return outcome
            outcome.results[step.id] = result

        return outcome

    # -------------------------------------------------------------- internals --
    def _order(self, plan: FrozenPlan) -> list[Step]:
        graph = {s.id: set(s.depends_on) for s in plan.steps}
        by_id = {s.id: s for s in plan.steps}
        return [by_id[key] for key in _topological(graph) if key in by_id]

    def _run_one(
        self,
        run_id: str,
        plan: FrozenPlan,
        step: Step,
        retries: dict[str, int],
        outcome: ExecutionOutcome,
    ) -> StepResult | None:
        spec = self._spec(step)
        while True:
            attempt = retries.get(step.id, 0) + 1
            retries[step.id] = attempt
            step_outcome = self.executor.run_step(run_id, step, attempt=attempt)
            verify_outcome = self.verifier.verify(step, step_outcome, spec)
            self.writer.emit(
                EventType.STEP_VERIFIED,
                {
                    "step_id": step.id,
                    "result": "passed" if verify_outcome.passed else "failed",
                    "checks": list(verify_outcome.checks),
                    "verification": verify_outcome.verification,
                    "reason": verify_outcome.reason,
                },
                run_id=run_id,
                step_id=step.id,
            )
            failure = classify(step_outcome, verify_outcome)
            if failure is None:
                return StepResult(step_id=step.id, outcome=step_outcome, verify=verify_outcome)

            self.writer.emit(
                EventType.FAILURE_CLASSIFIED,
                {
                    "step_id": step.id,
                    "class": failure.value,
                    "error_code": step_outcome.error_code or "",
                    "reason": verify_outcome.reason,
                },
                run_id=run_id,
                step_id=step.id,
            )
            info = self._decide(plan, step, failure, step_outcome, attempt)
            self.writer.emit(
                EventType.COMMITMENT_DECIDED,
                {
                    "step_id": step.id,
                    "decision": info.decision,
                    "damage": info.damage,
                    "threshold": info.threshold,
                    "attempt": attempt,
                    "failure_class": info.failure_class,
                },
                run_id=run_id,
                step_id=step.id,
            )

            if info.decision == Decision.RETRY.value:
                continue
            if info.decision == Decision.REPAIR.value and retries[step.id] <= self.policy.max_retries_transient:
                # 浅损伤：本步重跑（下游由 already_passed 之外的顺序自然重跑）。
                continue
            if info.decision == Decision.REPLAN.value:
                outcome.replan_for = info
                outcome.results[step.id] = StepResult(
                    step_id=step.id,
                    outcome=step_outcome,
                    verify=verify_outcome,
                    failure=failure.value,
                    decision=info.decision,
                )
                return None
            if info.decision == Decision.ESCALATE.value:
                outcome.suspended = self._request_approval(run_id, step, note="failure_escalation")
                outcome.results[step.id] = StepResult(
                    step_id=step.id,
                    outcome=step_outcome,
                    verify=verify_outcome,
                    failure=failure.value,
                    decision=info.decision,
                )
                return None

            outcome.failed = True
            outcome.reason = f"{step.id}:{failure.value}:{step_outcome.error_code or verify_outcome.reason}"
            outcome.results[step.id] = StepResult(
                step_id=step.id,
                outcome=step_outcome,
                verify=verify_outcome,
                failure=failure.value,
                decision=Decision.ABANDON.value,
            )
            return None

    def _decide(
        self,
        plan: FrozenPlan,
        step: Step,
        failure: FailureClass,
        step_outcome: StepOutcome,
        attempt: int,
    ) -> FailureInfo:
        graph = {s.id: set(s.depends_on) for s in plan.steps}
        damage = _damage(graph, step.id)
        threshold = self.policy.threshold_for(_parallelism(graph))

        if failure is FailureClass.TRANSIENT and attempt <= self.policy.max_retries_transient:
            decision = Decision.RETRY
        elif failure in (FailureClass.DETERMINISTIC,):
            # 确定性失败：计划前提不成立 → 深损伤处理（交回 pipeline 决定是否 replan）。
            decision = Decision.REPLAN if damage >= threshold else Decision.ESCALATE
        elif damage >= threshold:
            decision = Decision.REPLAN
        else:
            decision = Decision.REPAIR

        return FailureInfo(
            step_id=step.id,
            failure_class=failure.value,
            error_code=step_outcome.error_code,
            damage=damage,
            threshold=threshold,
            decision=decision.value,
        )

    # --------------------------------------------------------------- approval --
    def _needs_approval(self, step: Step) -> bool:
        if step.gated:
            return True
        spec = self._spec(step)
        if spec is None:
            return False
        side_effect = str(getattr(spec.side_effect, "value", spec.side_effect))
        return side_effect == "irreversible" and spec.name not in self.auto_approve

    def _request_approval(self, run_id: str, step: Step, *, note: str = "") -> Suspension:
        token = uuid.uuid4().hex
        payload_hash = digest_of(dict(step.args or {}))
        self.writer.emit(
            EventType.APPROVAL_REQUESTED,
            {
                "step_id": step.id,
                "token": token,
                "payload_hash": payload_hash,
                "expires_at": time.time() + APPROVAL_TTL_S,
                "tool": step.tool,
                "note": note,
            },
            run_id=run_id,
            step_id=step.id,
        )
        self.writer.emit(EventType.RUN_SUSPENDED, {"at_step": step.id}, run_id=run_id, step_id=step.id)
        return Suspension(approval_id=token, step_id=step.id, payload_hash=payload_hash)

    # -------------------------------------------------------------- helpers --
    def _spec(self, step: Step) -> ToolSpec | None:
        try:
            return self.registry.get(step.tool)
        except KeyError:
            return None

    def _cancelled(self) -> bool:
        return bool(self._cancel is not None and self._cancel.is_set())

    def _emit_cancel(self, run_id: str) -> None:
        self.writer.emit(EventType.RUN_CANCELLED, {"reason": "user cancelled"}, run_id=run_id)


def _damage(graph: dict[str, set[str]], step_id: str) -> float:
    """损伤深度 = 受影响的步数 / 总步数（含自身）。"""
    total = max(1, len(graph))
    affected = 1
    changed = True
    downstream = {step_id}
    while changed:
        changed = False
        for key, deps in graph.items():
            if key in downstream:
                continue
            if deps & downstream:
                downstream.add(key)
                affected += 1
                changed = True
    return min(1.0, affected / total)


def _parallelism(graph: dict[str, set[str]]) -> int:
    """计划并行宽度：同一层可并行的最大任务数（全串行 = 1）。"""
    if not graph:
        return 1
    depth: dict[str, int] = {}

    def level(key: str, trail: frozenset[str] = frozenset()) -> int:
        if key in depth:
            return depth[key]
        if key in trail:
            return 1
        deps = graph.get(key) or set()
        value = 1 + (max((level(d, trail | {key}) for d in deps), default=0))
        depth[key] = value
        return value

    widths: dict[int, int] = {}
    for key in graph:
        widths[level(key)] = widths.get(level(key), 0) + 1
    return max(widths.values()) if widths else 1
