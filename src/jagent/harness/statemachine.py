"""JAgent v8 · 状态机。

两张表，不合并：
- run:   planning → running → (waiting_human ↔ running) → completed / failed / cancelled
- step:  pending → running → passed / failed → (pending) / skipped；passed → stale → pending

`waiting_human` 只属于 run；`stale` 只属于 step。非法转移在**写入侧**拒绝，
拒绝本身也写成事件（`illegal: true`），因为「拒过」也是事实。
"""

from __future__ import annotations

from typing import cast

from ..contracts import RunStateError, RunStatus, StepStatus

#: 两张转移表用现成的 StrEnum 做键；枚举值与事件 payload 里的字符串逐字相同。
RUN_TRANSITIONS: dict[RunStatus, frozenset[RunStatus]] = {
    RunStatus.PLANNING: frozenset({RunStatus.RUNNING, RunStatus.FAILED, RunStatus.CANCELLED}),
    # running / waiting_human 允许自环：审批链（APPROVAL_RECEIVED 把投影置为
    # running，随后的 RUN_RESUMED 是对当前状态的再声明）与挂起中的重复请求
    # （supersede 旧 token，HumanCenter 既有设计）都不是"转移"，是确认。
    # planning 没有自环：重复 run.started 是 bug，要拒（BUG2-02 守卫）。
    RunStatus.RUNNING: frozenset(
        {
            RunStatus.WAITING_HUMAN,
            RunStatus.COMPLETED,
            RunStatus.FAILED,
            RunStatus.CANCELLED,
            RunStatus.RUNNING,
        }
    ),
    RunStatus.WAITING_HUMAN: frozenset(
        {
            RunStatus.RUNNING,
            RunStatus.FAILED,
            RunStatus.CANCELLED,
            RunStatus.WAITING_HUMAN,
        }
    ),
    RunStatus.COMPLETED: frozenset(),
    RunStatus.FAILED: frozenset(),
    RunStatus.CANCELLED: frozenset(),
}

STEP_TRANSITIONS: dict[StepStatus, frozenset[StepStatus]] = {
    StepStatus.PENDING: frozenset({StepStatus.RUNNING, StepStatus.SKIPPED}),
    StepStatus.RUNNING: frozenset({StepStatus.PASSED, StepStatus.FAILED}),
    StepStatus.FAILED: frozenset({StepStatus.PENDING, StepStatus.SKIPPED}),
    StepStatus.PASSED: frozenset({StepStatus.STALE}),
    StepStatus.STALE: frozenset({StepStatus.PENDING, StepStatus.RUNNING}),
    StepStatus.SKIPPED: frozenset(),
}

RUN_TERMINAL = frozenset({RunStatus.COMPLETED, RunStatus.FAILED, RunStatus.CANCELLED})


class IllegalTransitionError(RunStateError):
    def __init__(self, layer: str, from_: str, to: str) -> None:
        self.layer = layer
        self.from_ = from_
        self.to = to
        super().__init__(f"illegal {layer} transition: {from_} -> {to}")


def run_can(from_: str, to: str) -> bool:
    return cast(RunStatus, to) in RUN_TRANSITIONS.get(cast(RunStatus, from_), frozenset())


def step_can(from_: str, to: str) -> bool:
    return cast(StepStatus, to) in STEP_TRANSITIONS.get(cast(StepStatus, from_), frozenset())


def ensure_run(from_: str, to: str) -> None:
    if not run_can(from_, to):
        raise IllegalTransitionError("run", from_, to)


def ensure_step(from_: str, to: str) -> None:
    if not step_can(from_, to):
        raise IllegalTransitionError("step", from_, to)
