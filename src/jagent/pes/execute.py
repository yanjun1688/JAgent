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

from .commitment import FailureInfo, decide
from .contracts import (
    EventType,
    FailureClass,
    Step,
    StepOutcome,
    ToolSpec,
    VerifyOutcome,
    digest_of,
)
from .harness.classify import classify
from .harness.executor import Executor
from .harness.registry import ToolRegistry
from .harness.verify import Verifier
from .harness.writer import Writer
from .planning import _topological
from .types import CommitmentPolicy, Decision, FrozenPlan

APPROVAL_TTL_S = 3600.0


@dataclass(frozen=True)
class Suspension:
    """一次审批挂起：恢复时凭 `approval_id` 回到这一步。"""

    approval_id: str
    step_id: str
    payload_hash: str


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
    #: 修订被拒的原因（与"修订产不出计划"区分开）。
    replan_reason: str = ""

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
        plan_version: int = 0,
        max_wall_s: float | None = None,
    ) -> None:
        self.executor = executor
        self.verifier = verifier
        self.registry = registry
        self.writer = writer
        self.policy = policy
        self.auto_approve = auto_approve
        self._cancel = cancel
        self.plan_version = plan_version
        self.max_wall_s = max_wall_s

    # ------------------------------------------------------------------ api --
    def run(
        self,
        run_id: str,
        plan: FrozenPlan,
        *,
        already_passed: frozenset[str] = frozenset(),
        approved: frozenset[str] = frozenset(),
        initial_steps: int = 0,
    ) -> ExecutionOutcome:
        outcome = ExecutionOutcome()
        order = self._order(plan)
        if len(order) != len(plan.steps):
            # 依赖图有环/不可解时 `_topological` 会漏步；宁可失败，也不能"零执行却报完成"。
            outcome.failed = True
            outcome.reason = "plan_not_executable"
            return outcome
        retries: dict[str, int] = {}
        repairs: dict[str, int] = {}
        steps_run = [max(0, int(initial_steps))]
        deadline = time.perf_counter() + self.max_wall_s if self.max_wall_s is not None else None

        for step in order:
            if step.id in already_passed:
                continue
            # 取消是**协作**的：这里只标记退出，终态由 pipeline 在关闭阶段后写入，
            # 否则 stage.finished 会落在终态之后（B2）。
            if self._cancelled():
                outcome.cancelled = True
                outcome.reason = "cancelled"
                return outcome
            if deadline is not None and time.perf_counter() > deadline:
                outcome.failed = True
                outcome.reason = "budget_exhausted: wall"
                return outcome

            if step.id not in approved and self._needs_approval(step):
                outcome.suspended = self._request_approval(run_id, step)
                return outcome

            result = self._run_one(run_id, plan, step, retries, repairs, outcome, steps_run)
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
        repairs: dict[str, int],
        outcome: ExecutionOutcome,
        steps_run: list[int],
    ) -> StepResult | None:
        spec = self._spec(step)
        while True:
            attempt = retries.get(step.id, 0) + 1
            retries[step.id] = attempt
            step_outcome = self.executor.run_step(run_id, step, attempt=attempt)
            steps_run[0] += 1
            self.writer.emit(
                EventType.BUDGET_CONSUMED,
                {"kind": "step", "delta": 1, "total": steps_run[0]},
                run_id=run_id,
                step_id=step.id,
            )
            if self._cancelled():
                outcome.cancelled = True
                outcome.reason = "cancelled"
                return None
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
            info = self._decide(plan, step, failure, step_outcome, verify_outcome.reason, attempt, repairs)
            self.writer.emit(
                EventType.COMMITMENT_DECIDED,
                {
                    "step_id": step.id,
                    "decision": info.decision,
                    "damage": info.damage,
                    "threshold": info.threshold,
                    "attempt": attempt,
                    "failure_class": info.failure_class,
                    "plan_version": self.plan_version,
                },
                run_id=run_id,
                step_id=step.id,
            )

            if info.decision == Decision.RETRY.value:
                continue
            if info.decision == Decision.REPAIR.value:
                # 浅损伤：本步局部重跑一次；次数上限由 policy 决定（见 commitment.decide）。
                repairs[step.id] = repairs.get(step.id, 0) + 1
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
        verify_reason: str,
        attempt: int,
        repairs: dict[str, int],
    ) -> FailureInfo:
        graph = {s.id: set(s.depends_on) for s in plan.steps}
        spec = self._spec(step)
        side_effect = str(getattr(spec.side_effect, "value", spec.side_effect)) if spec is not None else ""
        allow_transient = not (side_effect == "irreversible" and step_outcome.error_code == "timeout")
        return decide(
            policy=self.policy,
            graph=graph,
            step_id=step.id,
            failure=failure,
            attempt=attempt,
            repairs=repairs.get(step.id, 0),
            error_code=step_outcome.error_code,
            error_message=step_outcome.error_message or verify_reason,
            allow_transient_retry=allow_transient,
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
