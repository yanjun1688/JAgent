"""CodeRunner 的纯数据契约与边界校验。

约束：
* 只放数据与纯校验，不碰文件系统、进程或模型；
* 所有 ``to_dict`` 先调用 ``validate()``，输出必须能被 ``from_dict()`` 完整还原；
* 非法输入显式抛 ``ValueError`` 并指出具体字段名（Fail-Closed）。
"""

from __future__ import annotations

import json
import math
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any, cast

from ...contracts import canonical_json

DEFAULT_MAX_TURNS = 10
DEFAULT_MAX_TOKENS = 100_000
DEFAULT_MAX_WALL_S = 120.0
DEFAULT_MAX_EXECS = 10
DEFAULT_EXEC_TIMEOUT_S = 30.0
DEFAULT_MAX_OUTPUT_BYTES = 2 * 1024 * 1024


class CodeRunStatus(StrEnum):
    """临时代码执行子任务的收口状态。"""

    COMPLETED = "completed"
    UNRESOLVED = "unresolved"
    ERROR = "error"


def _require_text(value: object, name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{name} must be a non-empty string")
    return value


def _require_int(value: object, name: str, *, minimum: int = 0) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < minimum:
        raise ValueError(f"{name} must be an int >= {minimum}, got {value!r}")
    return value


def _require_positive_float(value: object, name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} must be a positive number, got {value!r}")
    num = float(value)
    if not math.isfinite(num) or num <= 0.0:
        raise ValueError(f"{name} must be a positive finite number, got {value!r}")
    return num


def _string_tuple(value: object, name: str) -> tuple[str, ...]:
    if isinstance(value, str) or not isinstance(value, (list, tuple)):
        raise ValueError(f"{name} must be a sequence of strings")
    out: list[str] = []
    for item in value:
        if not isinstance(item, str) or not item.strip():
            raise ValueError(f"{name} must contain non-empty strings")
        out.append(item)
    return tuple(out)


def _validate_json_dict(value: object, name: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise ValueError(f"{name} must be a dict")
    try:
        encoded = canonical_json(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{name} must be JSON-serializable: {exc}") from exc
    return cast(dict[str, Any], json.loads(encoded))


def _validate_str_map(value: object, name: str) -> dict[str, str]:
    if not isinstance(value, dict):
        raise ValueError(f"{name} must be a dict")
    out: dict[str, str] = {}
    for key, item in value.items():
        if not isinstance(key, str) or not key.strip():
            raise ValueError(f"{name} keys must be non-empty strings")
        if not isinstance(item, str) or not item.strip():
            raise ValueError(f"{name} values must be non-empty strings")
        out[key] = item
    return out


def _require_mapping(value: object, name: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise ValueError(f"{name} must be a dict")
    return value


@dataclass(frozen=True)
class TaskBudget:
    """长任务执行硬预算；任一维度超限即停止，禁止静默放宽。"""

    max_turns: int = DEFAULT_MAX_TURNS
    max_tokens: int = DEFAULT_MAX_TOKENS
    max_wall_s: float = DEFAULT_MAX_WALL_S
    max_execs: int = DEFAULT_MAX_EXECS
    exec_timeout_s: float = DEFAULT_EXEC_TIMEOUT_S
    max_output_bytes: int = DEFAULT_MAX_OUTPUT_BYTES

    def validate(self) -> None:
        _require_int(self.max_turns, "max_turns", minimum=1)
        _require_int(self.max_tokens, "max_tokens", minimum=1)
        _require_int(self.max_execs, "max_execs", minimum=1)
        _require_int(self.max_output_bytes, "max_output_bytes", minimum=1)
        wall = _require_positive_float(self.max_wall_s, "max_wall_s")
        exec_timeout = _require_positive_float(self.exec_timeout_s, "exec_timeout_s")
        if exec_timeout > wall:
            raise ValueError(f"exec_timeout_s ({exec_timeout}) cannot exceed max_wall_s ({wall})")

    def to_dict(self) -> dict[str, Any]:
        self.validate()
        return {
            "max_turns": self.max_turns,
            "max_tokens": self.max_tokens,
            "max_wall_s": float(self.max_wall_s),
            "max_execs": self.max_execs,
            "exec_timeout_s": float(self.exec_timeout_s),
            "max_output_bytes": self.max_output_bytes,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> TaskBudget:
        raw = _require_mapping(data, "budget")
        budget = cls(
            max_turns=_require_int(raw.get("max_turns", DEFAULT_MAX_TURNS), "max_turns", minimum=1),
            max_tokens=_require_int(raw.get("max_tokens", DEFAULT_MAX_TOKENS), "max_tokens", minimum=1),
            max_wall_s=_require_positive_float(raw.get("max_wall_s", DEFAULT_MAX_WALL_S), "max_wall_s"),
            max_execs=_require_int(raw.get("max_execs", DEFAULT_MAX_EXECS), "max_execs", minimum=1),
            exec_timeout_s=_require_positive_float(raw.get("exec_timeout_s", DEFAULT_EXEC_TIMEOUT_S), "exec_timeout_s"),
            max_output_bytes=_require_int(
                raw.get("max_output_bytes", DEFAULT_MAX_OUTPUT_BYTES), "max_output_bytes", minimum=1
            ),
        )
        budget.validate()
        return budget


@dataclass(frozen=True)
class CodeRunTask:
    """PES 派发给 CodeRunner 的输入任务。"""

    goal: str
    inputs: dict[str, Any] = field(default_factory=dict)
    budget: TaskBudget = field(default_factory=TaskBudget)

    def validate(self) -> None:
        _require_text(self.goal, "goal")
        _validate_json_dict(self.inputs, "inputs")
        if not isinstance(self.budget, TaskBudget):
            raise ValueError("budget must be a TaskBudget")
        self.budget.validate()

    def to_dict(self) -> dict[str, Any]:
        self.validate()
        return {
            "goal": self.goal,
            "inputs": _validate_json_dict(self.inputs, "inputs"),
            "budget": self.budget.to_dict(),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> CodeRunTask:
        raw = _require_mapping(data, "task")
        budget_raw = raw.get("budget")
        budget = budget_raw if isinstance(budget_raw, TaskBudget) else TaskBudget.from_dict(budget_raw or {})
        task = cls(
            goal=_require_text(raw.get("goal"), "goal"),
            inputs=_validate_json_dict(raw.get("inputs", {}), "inputs"),
            budget=budget,
        )
        task.validate()
        return task


@dataclass(frozen=True)
class ExecObservation:
    """沙箱内单次执行脚本的确定性观测事实。"""

    script_path: str
    exit_code: int
    stdout: str = ""
    stderr: str = ""
    duration_ms: int = 0
    timed_out: bool = False
    output_files: tuple[str, ...] = ()

    def validate(self) -> None:
        _require_text(self.script_path, "script_path")
        if isinstance(self.exit_code, bool) or not isinstance(self.exit_code, int):
            raise ValueError(f"exit_code must be an int, got {self.exit_code!r}")
        if not isinstance(self.stdout, str):
            raise ValueError("stdout must be a string")
        if not isinstance(self.stderr, str):
            raise ValueError("stderr must be a string")
        _require_int(self.duration_ms, "duration_ms", minimum=0)
        if not isinstance(self.timed_out, bool):
            raise ValueError("timed_out must be a bool")
        _string_tuple(self.output_files, "output_files")

    def to_dict(self) -> dict[str, Any]:
        self.validate()
        return {
            "script_path": self.script_path,
            "exit_code": self.exit_code,
            "stdout": self.stdout,
            "stderr": self.stderr,
            "duration_ms": self.duration_ms,
            "timed_out": self.timed_out,
            "output_files": list(self.output_files),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> ExecObservation:
        raw = _require_mapping(data, "observation")
        obs = cls(
            script_path=_require_text(raw.get("script_path"), "script_path"),
            exit_code=_require_signed_int(raw.get("exit_code"), "exit_code"),
            stdout=_require_str_field(raw.get("stdout", ""), "stdout"),
            stderr=_require_str_field(raw.get("stderr", ""), "stderr"),
            duration_ms=_require_int(raw.get("duration_ms", 0), "duration_ms", minimum=0),
            timed_out=_require_bool_field(raw.get("timed_out", False), "timed_out"),
            output_files=_string_tuple(raw.get("output_files", ()), "output_files"),
        )
        obs.validate()
        return obs


@dataclass(frozen=True)
class CodeRunResult:
    """环境销毁前落库后的结构化交付结果。"""

    status: CodeRunStatus
    answer: str = ""
    output_data: dict[str, Any] = field(default_factory=dict)
    output_artifacts: tuple[str, ...] = ()
    output_files: dict[str, str] = field(default_factory=dict)
    turns: int = 0
    execs: int = 0
    tokens_in: int = 0
    tokens_out: int = 0
    journal_artifact: str = ""
    unresolved: tuple[str, ...] = ()

    def validate(self) -> None:
        if not isinstance(self.status, CodeRunStatus):
            raise ValueError(f"status must be a CodeRunStatus, got {self.status!r}")
        if not isinstance(self.answer, str):
            raise ValueError("answer must be a string")
        _validate_json_dict(self.output_data, "output_data")
        _string_tuple(self.output_artifacts, "output_artifacts")
        _validate_str_map(self.output_files, "output_files")
        _require_int(self.turns, "turns", minimum=0)
        _require_int(self.execs, "execs", minimum=0)
        _require_int(self.tokens_in, "tokens_in", minimum=0)
        _require_int(self.tokens_out, "tokens_out", minimum=0)
        if not isinstance(self.journal_artifact, str):
            raise ValueError("journal_artifact must be a string")
        _string_tuple(self.unresolved, "unresolved")
        if self.status is CodeRunStatus.COMPLETED and self.execs < 1:
            raise ValueError("status=completed requires at least one deterministic execution (execs >= 1)")

    def to_dict(self) -> dict[str, Any]:
        self.validate()
        return {
            "status": self.status.value,
            "answer": self.answer,
            "output_data": _validate_json_dict(self.output_data, "output_data"),
            "output_artifacts": list(self.output_artifacts),
            "output_files": _validate_str_map(self.output_files, "output_files"),
            "turns": self.turns,
            "execs": self.execs,
            "tokens_in": self.tokens_in,
            "tokens_out": self.tokens_out,
            "journal_artifact": self.journal_artifact,
            "unresolved": list(self.unresolved),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> CodeRunResult:
        raw = _require_mapping(data, "result")
        raw_status = raw.get("status")
        try:
            status = CodeRunStatus(str(raw_status))
        except ValueError as exc:
            allowed = [item.value for item in CodeRunStatus]
            raise ValueError(f"status must be one of {allowed}, got {raw_status!r}") from exc
        result = cls(
            status=status,
            answer=_require_str_field(raw.get("answer", ""), "answer"),
            output_data=_validate_json_dict(raw.get("output_data", {}), "output_data"),
            output_artifacts=_string_tuple(raw.get("output_artifacts", ()), "output_artifacts"),
            output_files=_validate_str_map(raw.get("output_files", {}), "output_files"),
            turns=_require_int(raw.get("turns", 0), "turns", minimum=0),
            execs=_require_int(raw.get("execs", 0), "execs", minimum=0),
            tokens_in=_require_int(raw.get("tokens_in", 0), "tokens_in", minimum=0),
            tokens_out=_require_int(raw.get("tokens_out", 0), "tokens_out", minimum=0),
            journal_artifact=_require_str_field(raw.get("journal_artifact", ""), "journal_artifact"),
            unresolved=_string_tuple(raw.get("unresolved", ()), "unresolved"),
        )
        result.validate()
        return result


def _require_signed_int(value: object, name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{name} must be an int, got {value!r}")
    return value


def _require_str_field(value: object, name: str) -> str:
    if not isinstance(value, str):
        raise ValueError(f"{name} must be a string")
    return value


def _require_bool_field(value: object, name: str) -> bool:
    if not isinstance(value, bool):
        raise ValueError(f"{name} must be a bool")
    return value
