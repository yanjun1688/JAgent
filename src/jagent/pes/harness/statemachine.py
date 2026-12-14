"""PES Run 状态机。

- run: planning → running → (waiting_human ↔ running) → completed / failed / cancelled

非法转移在写入侧拒绝，拒绝本身也写成 `run.transition_rejected` 事件。
"""

from __future__ import annotations

from typing import cast

from ..contracts import RunStateError, RunStatus

#: 转移表用现成的 StrEnum 做键；枚举值与事件 payload 里的字符串逐字相同。
RUN_TRANSITIONS: dict[RunStatus, frozenset[RunStatus]] = {
    RunStatus.PLANNING: frozenset({RunStatus.RUNNING, RunStatus.FAILED, RunStatus.CANCELLED}),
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

RUN_TERMINAL = frozenset({RunStatus.COMPLETED, RunStatus.FAILED, RunStatus.CANCELLED})


class IllegalTransitionError(RunStateError):
    def __init__(self, layer: str, from_: str, to: str) -> None:
        self.layer = layer
        self.from_ = from_
        self.to = to
        super().__init__(f"illegal {layer} transition: {from_} -> {to}")


def run_can(from_: str, to: str) -> bool:
    return cast(RunStatus, to) in RUN_TRANSITIONS.get(cast(RunStatus, from_), frozenset())


def ensure_run(from_: str, to: str) -> None:
    if not run_can(from_, to):
        raise IllegalTransitionError("run", from_, to)
