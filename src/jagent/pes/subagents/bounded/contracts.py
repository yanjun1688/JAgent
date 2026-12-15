"""BoundedExplorer 的纯数据契约与边界校验。"""

from __future__ import annotations

import json
import math
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any, cast

from ...contracts import canonical_json

DEFAULT_MAX_ITERATIONS = 8
DEFAULT_MAX_TOOL_CALLS = 16
DEFAULT_MAX_CALLS_PER_TURN = 5
DEFAULT_MAX_TOKENS = 80_000
DEFAULT_MAX_WALL_S = 90.0
DEFAULT_MAX_OBS_CHARS = 4_000


class BoundedStatus(StrEnum):
    """只读有界探索的收口状态。"""

    COMPLETED = "completed"
    UNRESOLVED = "unresolved"
    ERROR = "error"


def _require_text(value: object, name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{name} must be a non-empty string")
    return value


def _require_str(value: object, name: str) -> str:
    if not isinstance(value, str):
        raise ValueError(f"{name} must be a string")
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


def _require_mapping(value: object, name: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise ValueError(f"{name} must be a dict")
    return value


@dataclass(frozen=True)
class BoundedBudget:
    """只读有界探索的四维硬预算；任一维度超限即熔断。"""

    max_iterations: int = DEFAULT_MAX_ITERATIONS
    max_tool_calls: int = DEFAULT_MAX_TOOL_CALLS
    max_calls_per_turn: int = DEFAULT_MAX_CALLS_PER_TURN
    max_tokens: int = DEFAULT_MAX_TOKENS
    max_wall_s: float = DEFAULT_MAX_WALL_S
    max_obs_chars: int = DEFAULT_MAX_OBS_CHARS

    def validate(self) -> None:
        _require_int(self.max_iterations, "max_iterations", minimum=1)
        _require_int(self.max_tool_calls, "max_tool_calls", minimum=1)
        _require_int(self.max_calls_per_turn, "max_calls_per_turn", minimum=1)
        _require_int(self.max_tokens, "max_tokens", minimum=1)
        _require_positive_float(self.max_wall_s, "max_wall_s")
        _require_int(self.max_obs_chars, "max_obs_chars", minimum=200)

    def to_dict(self) -> dict[str, Any]:
        self.validate()
        return {
            "max_iterations": self.max_iterations,
            "max_tool_calls": self.max_tool_calls,
            "max_calls_per_turn": self.max_calls_per_turn,
            "max_tokens": self.max_tokens,
            "max_wall_s": float(self.max_wall_s),
            "max_obs_chars": self.max_obs_chars,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> BoundedBudget:
        raw = _require_mapping(data, "budget")
        budget = cls(
            max_iterations=_require_int(raw.get("max_iterations", DEFAULT_MAX_ITERATIONS), "max_iterations", minimum=1),
            max_tool_calls=_require_int(raw.get("max_tool_calls", DEFAULT_MAX_TOOL_CALLS), "max_tool_calls", minimum=1),
            max_calls_per_turn=_require_int(
                raw.get("max_calls_per_turn", DEFAULT_MAX_CALLS_PER_TURN), "max_calls_per_turn", minimum=1
            ),
            max_tokens=_require_int(raw.get("max_tokens", DEFAULT_MAX_TOKENS), "max_tokens", minimum=1),
            max_wall_s=_require_positive_float(raw.get("max_wall_s", DEFAULT_MAX_WALL_S), "max_wall_s"),
            max_obs_chars=_require_int(raw.get("max_obs_chars", DEFAULT_MAX_OBS_CHARS), "max_obs_chars", minimum=200),
        )
        budget.validate()
        return budget


@dataclass(frozen=True)
class BoundedTask:
    """派发给 BoundedExplorer 的只读探索任务。"""

    goal: str
    context: dict[str, Any] = field(default_factory=dict)
    allowed_tools: tuple[str, ...] = ()
    budget: BoundedBudget = field(default_factory=BoundedBudget)

    def validate(self) -> None:
        _require_text(self.goal, "goal")
        _validate_json_dict(self.context, "context")
        _string_tuple(self.allowed_tools, "allowed_tools")
        if not isinstance(self.budget, BoundedBudget):
            raise ValueError("budget must be a BoundedBudget")
        self.budget.validate()

    def to_dict(self) -> dict[str, Any]:
        self.validate()
        return {
            "goal": self.goal,
            "context": _validate_json_dict(self.context, "context"),
            "allowed_tools": list(self.allowed_tools),
            "budget": self.budget.to_dict(),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> BoundedTask:
        raw = _require_mapping(data, "task")
        budget_raw = raw.get("budget")
        budget = budget_raw if isinstance(budget_raw, BoundedBudget) else BoundedBudget.from_dict(budget_raw or {})
        task = cls(
            goal=_require_text(raw.get("goal"), "goal"),
            context=_validate_json_dict(raw.get("context", {}), "context"),
            allowed_tools=_string_tuple(raw.get("allowed_tools", ()), "allowed_tools"),
            budget=budget,
        )
        task.validate()
        return task


@dataclass(frozen=True)
class ToolEvidence:
    """一次只读工具调用的溯源证据。"""

    tool: str
    args: dict[str, Any]
    ok: bool
    artifact_id: str = ""
    error_code: str = ""
    summary: str = ""

    def validate(self) -> None:
        _require_text(self.tool, "tool")
        _validate_json_dict(self.args, "args")
        if not isinstance(self.ok, bool):
            raise ValueError("ok must be a bool")
        _require_str(self.artifact_id, "artifact_id")
        _require_str(self.error_code, "error_code")
        _require_str(self.summary, "summary")

    def to_dict(self) -> dict[str, Any]:
        self.validate()
        return {
            "tool": self.tool,
            "args": _validate_json_dict(self.args, "args"),
            "ok": self.ok,
            "artifact_id": self.artifact_id,
            "error_code": self.error_code,
            "summary": self.summary,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> ToolEvidence:
        raw = _require_mapping(data, "evidence")
        ok = raw.get("ok")
        if not isinstance(ok, bool):
            raise ValueError("ok must be a bool")
        ev = cls(
            tool=_require_text(raw.get("tool"), "tool"),
            args=_validate_json_dict(raw.get("args", {}), "args"),
            ok=ok,
            artifact_id=_require_str(raw.get("artifact_id", ""), "artifact_id"),
            error_code=_require_str(raw.get("error_code", ""), "error_code"),
            summary=_require_str(raw.get("summary", ""), "summary"),
        )
        ev.validate()
        return ev


@dataclass(frozen=True)
class BoundedResult:
    """只读有界探索的结构化交付结果。"""

    status: BoundedStatus
    answer: str = ""
    findings: dict[str, Any] = field(default_factory=dict)
    evidence: tuple[ToolEvidence, ...] = ()
    gaps: tuple[str, ...] = ()
    iterations: int = 0
    tool_calls: int = 0
    tokens_in: int = 0
    tokens_out: int = 0
    journal_artifact: str = ""
    unresolved: tuple[str, ...] = ()

    def validate(self) -> None:
        if not isinstance(self.status, BoundedStatus):
            raise ValueError(f"status must be a BoundedStatus, got {self.status!r}")
        _require_str(self.answer, "answer")
        _validate_json_dict(self.findings, "findings")
        for item in self.evidence:
            if not isinstance(item, ToolEvidence):
                raise ValueError("evidence must contain ToolEvidence items")
            item.validate()
        _string_tuple(self.gaps, "gaps")
        _require_int(self.iterations, "iterations", minimum=0)
        _require_int(self.tool_calls, "tool_calls", minimum=0)
        _require_int(self.tokens_in, "tokens_in", minimum=0)
        _require_int(self.tokens_out, "tokens_out", minimum=0)
        _require_str(self.journal_artifact, "journal_artifact")
        _string_tuple(self.unresolved, "unresolved")
        if self.status is BoundedStatus.COMPLETED and not any(item.ok for item in self.evidence):
            raise ValueError("status=completed requires at least one successful read-only tool call")

    def to_dict(self) -> dict[str, Any]:
        self.validate()
        return {
            "status": self.status.value,
            "answer": self.answer,
            "findings": _validate_json_dict(self.findings, "findings"),
            "evidence": [item.to_dict() for item in self.evidence],
            "gaps": list(self.gaps),
            "iterations": self.iterations,
            "tool_calls": self.tool_calls,
            "tokens_in": self.tokens_in,
            "tokens_out": self.tokens_out,
            "journal_artifact": self.journal_artifact,
            "unresolved": list(self.unresolved),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> BoundedResult:
        raw = _require_mapping(data, "result")
        raw_status = raw.get("status")
        try:
            status = BoundedStatus(str(raw_status))
        except ValueError as exc:
            allowed = [item.value for item in BoundedStatus]
            raise ValueError(f"status must be one of {allowed}, got {raw_status!r}") from exc
        raw_ev = raw.get("evidence", ())
        if not isinstance(raw_ev, (list, tuple)):
            raise ValueError("evidence must be a sequence")
        result = cls(
            status=status,
            answer=_require_str(raw.get("answer", ""), "answer"),
            findings=_validate_json_dict(raw.get("findings", {}), "findings"),
            evidence=tuple(item if isinstance(item, ToolEvidence) else ToolEvidence.from_dict(item) for item in raw_ev),
            gaps=_string_tuple(raw.get("gaps", ()), "gaps"),
            iterations=_require_int(raw.get("iterations", 0), "iterations", minimum=0),
            tool_calls=_require_int(raw.get("tool_calls", 0), "tool_calls", minimum=0),
            tokens_in=_require_int(raw.get("tokens_in", 0), "tokens_in", minimum=0),
            tokens_out=_require_int(raw.get("tokens_out", 0), "tokens_out", minimum=0),
            journal_artifact=_require_str(raw.get("journal_artifact", ""), "journal_artifact"),
            unresolved=_string_tuple(raw.get("unresolved", ()), "unresolved"),
        )
        result.validate()
        return result
