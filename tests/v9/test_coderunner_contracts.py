"""Wave 1 TDD：CodeRunner 契约与边界校验（正反向用例）。"""

from __future__ import annotations

from typing import Any

import pytest

from jagent.pes.subagents.coderunner import (
    CodeRunResult,
    CodeRunStatus,
    CodeRunTask,
    ExecObservation,
    TaskBudget,
)


def test_task_budget_round_trip_and_defaults() -> None:
    budget = TaskBudget()
    raw = budget.to_dict()
    restored = TaskBudget.from_dict(raw)
    assert restored == budget
    assert raw["max_turns"] == 10
    assert raw["max_wall_s"] == 120.0


@pytest.mark.parametrize(
    "kwargs",
    [
        {"max_turns": True},
        {"max_turns": 0},
        {"max_tokens": -1},
        {"max_execs": 0},
        {"max_output_bytes": 0},
        {"max_wall_s": False},
        {"max_wall_s": 0.0},
        {"max_wall_s": float("nan")},
        {"max_wall_s": float("inf")},
        {"exec_timeout_s": 0.0},
        {"exec_timeout_s": float("inf")},
        {"max_wall_s": 10.0, "exec_timeout_s": 15.0},
    ],
)
def test_task_budget_rejects_invalid_values(kwargs: dict[str, Any]) -> None:
    budget = TaskBudget(**kwargs)
    with pytest.raises(ValueError):
        budget.validate()


def test_code_run_task_round_trip_and_deep_copy() -> None:
    inputs: dict[str, Any] = {"tickers": ["600519.SH"], "meta": {"limit": 5}}
    task = CodeRunTask(
        goal="计算最新收盘价均值并输出 JSON",
        inputs=inputs,
        budget=TaskBudget(max_turns=6, max_wall_s=60.0, exec_timeout_s=20.0),
    )
    payload = task.to_dict()
    payload["inputs"]["tickers"].append("000001.SZ")
    assert task.inputs["tickers"] == ["600519.SH"]
    restored = CodeRunTask.from_dict(task.to_dict())
    assert restored == task


@pytest.mark.parametrize(
    ("goal", "inputs"),
    [
        ("", {}),
        ("   \n\t", {}),
        ("有效任务", "not-a-dict"),
        ("有效任务", {"bad": float("nan")}),
        ("有效任务", {"bad": object()}),
    ],
)
def test_code_run_task_rejects_invalid_inputs(goal: str, inputs: Any) -> None:
    task = CodeRunTask(goal=goal, inputs=inputs)
    with pytest.raises(ValueError):
        task.validate()


def test_exec_observation_round_trip() -> None:
    obs = ExecObservation(
        script_path="analyze.py",
        exit_code=0,
        stdout="结果=42\n",
        stderr="",
        duration_ms=128,
        timed_out=False,
        output_files=("out/result.json",),
    )
    restored = ExecObservation.from_dict(obs.to_dict())
    assert restored == obs


@pytest.mark.parametrize(
    "kwargs",
    [
        {"script_path": "  ", "exit_code": 0},
        {"script_path": "run.py", "exit_code": True},
        {"script_path": "run.py", "exit_code": 0, "duration_ms": -1},
        {"script_path": "run.py", "exit_code": 0, "duration_ms": False},
        {"script_path": "run.py", "exit_code": 0, "timed_out": "yes"},
        {"script_path": "run.py", "exit_code": 0, "output_files": ("",)},
    ],
)
def test_exec_observation_rejects_invalid_fields(kwargs: dict[str, Any]) -> None:
    obs = ExecObservation(**kwargs)
    with pytest.raises(ValueError):
        obs.validate()


def test_code_run_result_round_trip() -> None:
    result = CodeRunResult(
        status=CodeRunStatus.COMPLETED,
        answer="已完成计算",
        output_data={"mean": 12.5},
        output_artifacts=("a" * 64,),
        turns=2,
        execs=1,
        tokens_in=100,
        tokens_out=40,
        journal_artifact="b" * 64,
        unresolved=(),
    )
    restored = CodeRunResult.from_dict(result.to_dict())
    assert restored == result


@pytest.mark.parametrize(
    "kwargs",
    [
        {"status": "unknown", "execs": 1},
        {"status": CodeRunStatus.COMPLETED, "execs": 0},
        {"status": CodeRunStatus.UNRESOLVED, "turns": -1},
        {"status": CodeRunStatus.UNRESOLVED, "execs": True},
        {"status": CodeRunStatus.UNRESOLVED, "tokens_in": -5},
        {"status": CodeRunStatus.UNRESOLVED, "tokens_out": False},
        {"status": CodeRunStatus.UNRESOLVED, "output_data": {"bad": float("inf")}},
        {"status": CodeRunStatus.UNRESOLVED, "output_artifacts": ("  ",)},
    ],
)
def test_code_run_result_rejects_invalid_fields(kwargs: dict[str, Any]) -> None:
    result = CodeRunResult(**kwargs)
    with pytest.raises(ValueError):
        result.validate()
