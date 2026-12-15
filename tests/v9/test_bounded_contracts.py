"""E1 Wave 1 TDD：BoundedExplorer 纯数据契约与边界校验（正反向用例）。"""

from __future__ import annotations

from typing import Any

import pytest

from jagent.pes.subagents.bounded import (
    BoundedBudget,
    BoundedResult,
    BoundedStatus,
    BoundedTask,
    ToolEvidence,
)


def test_bounded_budget_round_trip() -> None:
    budget = BoundedBudget(
        max_iterations=4,
        max_tool_calls=10,
        max_calls_per_turn=2,
        max_tokens=20_000,
        max_wall_s=45.5,
        max_obs_chars=2_000,
    )
    restored = BoundedBudget.from_dict(budget.to_dict())
    assert restored == budget


@pytest.mark.parametrize(
    "kwargs",
    [
        {"max_iterations": 0},
        {"max_iterations": True},
        {"max_tool_calls": -1},
        {"max_calls_per_turn": 0},
        {"max_tokens": 0},
        {"max_wall_s": 0.0},
        {"max_wall_s": float("nan")},
        {"max_obs_chars": 50},
    ],
)
def test_bounded_budget_rejects_invalid_fields(kwargs: dict[str, Any]) -> None:
    budget = BoundedBudget(**kwargs)
    with pytest.raises(ValueError):
        budget.validate()


def test_bounded_task_round_trip() -> None:
    task = BoundedTask(
        goal="排查 workspace 里的配置异常",
        context={"hint": "config"},
        allowed_tools=("fs.list", "fs.read"),
        budget=BoundedBudget(max_iterations=3),
    )
    restored = BoundedTask.from_dict(task.to_dict())
    assert restored == task


@pytest.mark.parametrize(
    "kwargs",
    [
        {"goal": "   "},
        {"goal": "ok", "context": {"bad": float("inf")}},
        {"goal": "ok", "allowed_tools": ("",)},
    ],
)
def test_bounded_task_rejects_invalid_fields(kwargs: dict[str, Any]) -> None:
    task = BoundedTask(**kwargs)
    with pytest.raises(ValueError):
        task.validate()


def test_tool_evidence_and_bounded_result_round_trip() -> None:
    ev = ToolEvidence(
        tool="fs.read",
        args={"path": "notes.txt"},
        ok=True,
        artifact_id="a" * 64,
        summary="read 128 chars",
    )
    assert ToolEvidence.from_dict(ev.to_dict()) == ev

    result = BoundedResult(
        status=BoundedStatus.COMPLETED,
        answer="已定位问题",
        findings={"root_cause": "missing_key"},
        evidence=(ev,),
        gaps=(),
        iterations=2,
        tool_calls=2,
        tokens_in=200,
        tokens_out=80,
        journal_artifact="b" * 64,
    )
    assert BoundedResult.from_dict(result.to_dict()) == result


@pytest.mark.parametrize(
    "kwargs",
    [
        {"status": "bad_status"},
        {"status": BoundedStatus.COMPLETED, "evidence": ()},
        {
            "status": BoundedStatus.COMPLETED,
            "evidence": (ToolEvidence(tool="fs.read", args={"path": "x"}, ok=False, error_code="not_found"),),
        },
        {"status": BoundedStatus.UNRESOLVED, "iterations": -1},
        {"status": BoundedStatus.UNRESOLVED, "tool_calls": True},
        {"status": BoundedStatus.UNRESOLVED, "findings": {"x": float("nan")}},
    ],
)
def test_bounded_result_rejects_invalid_fields(kwargs: dict[str, Any]) -> None:
    result = BoundedResult(**kwargs)
    with pytest.raises(ValueError):
        result.validate()
