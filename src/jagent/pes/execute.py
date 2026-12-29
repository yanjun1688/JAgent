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
from concurrent.futures import ThreadPoolExecutor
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
from .types import CommitmentPolicy, Decision, FrozenPlan

APPROVAL_TTL_S = 30.0
DEFAULT_MAX_PARALLEL_READONLY = 4

#: 经人工批准一次后，可在同一会话后续调用中复用授权的工具。
#: 仅限该工具本身；``step.gated`` 的硬闸门和显式 auto_approve 语义不变。
SESSION_REUSABLE_APPROVAL_TOOLS: frozenset[str] = frozenset({"subagent.code_runner"})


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


@dataclass
class _StepBox:
    """单步隔离执行结果；并发批次下先写入盒子，再由主线程按确定顺序合入 ExecutionOutcome。"""

    result: StepResult
    replan_for: FailureInfo | None = None
    escalate: bool = False
    failed_reason: str = ""
    cancelled: bool = False


def _execution_layers(plan: FrozenPlan) -> list[list[Step]]:
    """按依赖深度将 DAG 分层；每层内部保持 `plan.steps` 原始顺序。"""
    steps = list(plan.steps)
    by_id = {step.id: step for step in steps}
    in_degree: dict[str, int] = {step.id: 0 for step in steps}
    children: dict[str, list[str]] = {step.id: [] for step in steps}
    for step in steps:
        for dep in set(step.depends_on):
            if dep not in by_id:
                return []
            in_degree[step.id] += 1
            children[dep].append(step.id)

    order_index = {step.id: idx for idx, step in enumerate(steps)}
    ready = [step for step in steps if in_degree[step.id] == 0]
    layers: list[list[Step]] = []
    while ready:
        layers.append(ready)
        next_ids: set[str] = set()
        for step in ready:
            for child_id in children[step.id]:
                in_degree[child_id] -= 1
                if in_degree[child_id] == 0:
                    next_ids.add(child_id)
        ready = sorted((by_id[sid] for sid in next_ids), key=lambda s: order_index[s.id])
    return layers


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
        max_parallel_readonly: int = DEFAULT_MAX_PARALLEL_READONLY,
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
        self.max_parallel_readonly = max(1, int(max_parallel_readonly))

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
        layers = _execution_layers(plan)
        if sum(len(layer) for layer in layers) != len(plan.steps):
            # 依赖图有环/不可解时会漏步；宁可失败，也不能"零执行却报完成"。
            outcome.failed = True
            outcome.reason = "plan_not_executable"
            return outcome
        steps_run = [max(0, int(initial_steps))]
        steps_lock = threading.Lock()
        deadline = time.perf_counter() + self.max_wall_s if self.max_wall_s is not None else None

        for layer in layers:
            pending = [step for step in layer if step.id not in already_passed]
            for is_parallel, batch in self._partition_layer(pending, approved):
                if self._cancelled():
                    outcome.cancelled = True
                    outcome.reason = "cancelled"
                    return outcome
                if deadline is not None and time.perf_counter() > deadline:
                    outcome.failed = True
                    outcome.reason = "budget_exhausted: wall"
                    return outcome
                if not is_parallel:
                    step = batch[0]
                    if step.id not in approved and self._needs_approval(step):
                        outcome.suspended = self._request_approval(run_id, step)
                        return outcome
                    box = self._run_step_isolated(run_id, plan, step, steps_run, steps_lock)
                    if not self._apply_box(run_id, step, box, outcome):
                        return outcome
                elif not self._run_parallel_batch(run_id, plan, batch, steps_run, steps_lock, outcome):
                    return outcome

        return outcome

    # -------------------------------------------------------------- internals --
    def _is_parallel_readonly(self, step: Step, approved: frozenset[str]) -> bool:
        if self.max_parallel_readonly <= 1:
            return False
        spec = self._spec(step)
        if spec is None or not spec.readonly:
            return False
        return step.id in approved or not self._needs_approval(step)

    def _partition_layer(self, steps: list[Step], approved: frozenset[str]) -> list[tuple[bool, list[Step]]]:
        batches: list[tuple[bool, list[Step]]] = []
        ro_buf: list[Step] = []
        for step in steps:
            if self._is_parallel_readonly(step, approved):
                ro_buf.append(step)
                continue
            if ro_buf:
                batches.append((len(ro_buf) > 1, ro_buf))
                ro_buf = []
            batches.append((False, [step]))
        if ro_buf:
            batches.append((len(ro_buf) > 1, ro_buf))
        return batches

    def _run_parallel_batch(
        self,
        run_id: str,
        plan: FrozenPlan,
        batch: list[Step],
        steps_run: list[int],
        steps_lock: threading.Lock,
        outcome: ExecutionOutcome,
    ) -> bool:
        workers = min(self.max_parallel_readonly, len(batch))
        with ThreadPoolExecutor(max_workers=workers) as pool:
            futures = [
                pool.submit(self._run_step_isolated, run_id, plan, step, steps_run, steps_lock) for step in batch
            ]
            boxes = [fut.result() for fut in futures]
        ok = True
        for step, box in zip(batch, boxes, strict=True):
            if not self._apply_box(run_id, step, box, outcome):
                ok = False
        return ok

    def _apply_box(self, run_id: str, step: Step, box: _StepBox, outcome: ExecutionOutcome) -> bool:
        if box.cancelled:
            outcome.cancelled = True
            outcome.reason = "cancelled"
            return False
        outcome.results[step.id] = box.result
        if box.replan_for is not None:
            outcome.replan_for = box.replan_for
            return False
        if box.escalate:
            outcome.suspended = self._request_approval(run_id, step, note="failure_escalation")
            return False
        if box.failed_reason:
            outcome.failed = True
            outcome.reason = box.failed_reason
            return False
        return True

    def _run_step_isolated(
        self,
        run_id: str,
        plan: FrozenPlan,
        step: Step,
        steps_run: list[int],
        steps_lock: threading.Lock,
    ) -> _StepBox:
        spec = self._spec(step)
        attempt = 0
        repairs = 0
        while True:
            attempt += 1
            step_outcome = self.executor.run_step(run_id, step, attempt=attempt)
            with steps_lock:
                steps_run[0] += 1
                total_steps = steps_run[0]
            self.writer.emit(
                EventType.BUDGET_CONSUMED,
                {"kind": "step", "delta": 1, "total": total_steps},
                run_id=run_id,
                step_id=step.id,
            )
            if self._cancelled():
                return _StepBox(
                    result=StepResult(step_id=step.id, outcome=step_outcome, verify=VerifyOutcome(passed=False)),
                    cancelled=True,
                )
            verify_outcome = self.verifier.verify(step, step_outcome, spec)
            self._emit_verified(run_id, step, verify_outcome)
            failure = classify(step_outcome, verify_outcome)
            if failure is None:
                return _StepBox(result=StepResult(step_id=step.id, outcome=step_outcome, verify=verify_outcome))
            info = self._classify_and_decide(
                run_id, plan, step, failure, step_outcome, verify_outcome.reason, attempt, repairs
            )
            if info.decision == Decision.RETRY.value:
                continue
            if info.decision == Decision.REPAIR.value:
                repairs += 1
                continue
            return self._terminal_box(step, step_outcome, verify_outcome, failure, info)

    def _emit_verified(self, run_id: str, step: Step, verify_outcome: VerifyOutcome) -> None:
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

    def _classify_and_decide(
        self,
        run_id: str,
        plan: FrozenPlan,
        step: Step,
        failure: FailureClass,
        step_outcome: StepOutcome,
        verify_reason: str,
        attempt: int,
        repairs: int,
    ) -> FailureInfo:
        self.writer.emit(
            EventType.FAILURE_CLASSIFIED,
            {
                "step_id": step.id,
                "class": failure.value,
                "error_code": step_outcome.error_code or "",
                "reason": verify_reason,
            },
            run_id=run_id,
            step_id=step.id,
        )
        info = self._decide(plan, step, failure, step_outcome, verify_reason, attempt, {step.id: repairs})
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
        return info

    def _terminal_box(
        self,
        step: Step,
        step_outcome: StepOutcome,
        verify_outcome: VerifyOutcome,
        failure: FailureClass,
        info: FailureInfo,
    ) -> _StepBox:
        decision = info.decision
        result = StepResult(
            step_id=step.id,
            outcome=step_outcome,
            verify=verify_outcome,
            failure=failure.value,
            decision=(
                decision if decision in {Decision.REPLAN.value, Decision.ESCALATE.value} else Decision.ABANDON.value
            ),
        )
        if decision == Decision.REPLAN.value:
            return _StepBox(result=result, replan_for=info)
        if decision == Decision.ESCALATE.value:
            return _StepBox(result=result, escalate=True)
        return _StepBox(
            result=result,
            failed_reason=f"{step.id}:{failure.value}:{step_outcome.error_code or verify_outcome.reason}",
        )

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
