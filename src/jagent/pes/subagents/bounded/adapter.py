"""PES 适配层：把 BoundedExplorer 暴露为 ToolBundle 与 bounded 能力。"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

from ...contracts import (
    ArtifactRef,
    Idempotency,
    Provenance,
    SideEffect,
    ToolResult,
    ToolSpec,
)
from ...harness.artifacts import ArtifactStore
from ...harness.cancellation import current_cancel_event
from ...harness.registry import ToolBundle, ToolRegistry
from ...ports import ModelPort
from .contracts import (
    DEFAULT_MAX_ITERATIONS,
    DEFAULT_MAX_WALL_S,
    BoundedBudget,
    BoundedResult,
    BoundedStatus,
    BoundedTask,
)
from .runtime import BoundedExplorer

EXPLORE_TOOL = "bounded.explore"
EXPLORE_CAPABILITY = "explore"

EXPLORE_ARGS_SCHEMA: dict[str, Any] = {
    "type": "object",
    "required": ["goal"],
    "properties": {
        "goal": {
            "type": "string",
            "description": "需要通过多跳只读查询逐步查清的开放调研或排查目标",
        },
        "namespaces": {
            "type": "array",
            "items": {"type": "string"},
            "description": "可选的命名空间范围（如 ['local'] 或 ['meta', 'a_share']）；省略时允许全部只读工具",
        },
        "context": {
            "type": "object",
            "description": "可选的上游已知线索字典",
        },
    },
}

EXPLORE_OBSERVATIONS: tuple[str, ...] = (
    "ok",
    "answer",
    "data",
    "evidence",
    "gaps",
    "journal_artifact_id",
    "metrics",
)

EXPLORE_OBSERVATIONS_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "ok": {"type": "boolean"},
        "answer": {"type": "string"},
        "data": {"type": "object"},
        "evidence": {"type": "array"},
        "gaps": {"type": "array"},
        "journal_artifact_id": {"type": "string"},
        "metrics": {
            "type": "object",
            "properties": {
                "iterations": {"type": "integer"},
                "tool_calls": {"type": "integer"},
                "tokens_in": {"type": "integer"},
                "tokens_out": {"type": "integer"},
            },
        },
    },
}


def explore_tool_spec(*, timeout_s: float = DEFAULT_MAX_WALL_S) -> ToolSpec:
    """构造 bounded.explore 对应的不可变 ToolSpec。"""
    return ToolSpec(
        name=EXPLORE_TOOL,
        version="1",
        args_schema=EXPLORE_ARGS_SCHEMA,
        side_effect=SideEffect.NONE,
        idempotency=Idempotency.NATURAL,
        error_codes=("invalid_args", "tool_exception"),
        timeout_s=timeout_s,
        readonly=True,
        description=(
            "Run a bounded read-only multi-hop exploration over allowed readonly tools; "
            "side-effect tools are strictly excluded."
        ),
        observations=EXPLORE_OBSERVATIONS,
        observation_provenance={
            "ok": Provenance.SELF_REPORTED,
            "answer": Provenance.DATA,
            "data": Provenance.DATA,
            "evidence": Provenance.DATA,
            "gaps": Provenance.DATA,
            "journal_artifact_id": Provenance.DATA,
            "metrics": Provenance.PROCESS,
        },
        observations_schema=EXPLORE_OBSERVATIONS_SCHEMA,
    )


def explore_capability_entry(*, max_iterations: int = DEFAULT_MAX_ITERATIONS) -> dict[str, Any]:
    """构造 BoundedCapabilityProvider 注册条目。"""
    return {
        "name": EXPLORE_CAPABILITY,
        "tools": (EXPLORE_TOOL,),
        "description": "在只读工具白名单与迭代预算内动态多跳查询并收敛结构化证据",
        "when_to_use": "仅用于单步查询无法预知后续分支的开放式多跳只读调研与排查；明确的单次取数优先使用常规能力",
        "input_schema": EXPLORE_ARGS_SCHEMA,
        "output_schema": {"type": "object", "properties": dict(EXPLORE_OBSERVATIONS_SCHEMA["properties"])},
        "side_effect": SideEffect.NONE.value,
        "max_iterations": max_iterations,
    }


def _effective_budget(base: BoundedBudget, timeout: float) -> BoundedBudget:
    max_wall_s = min(float(base.max_wall_s), float(timeout)) if timeout > 0 else float(base.max_wall_s)
    return BoundedBudget(
        max_iterations=base.max_iterations,
        max_tool_calls=base.max_tool_calls,
        max_calls_per_turn=base.max_calls_per_turn,
        max_tokens=base.max_tokens,
        max_wall_s=max_wall_s,
        max_obs_chars=base.max_obs_chars,
    )


def _collect_refs(artifacts: ArtifactStore, result: BoundedResult) -> tuple[ArtifactRef, ...]:
    refs: list[ArtifactRef] = []
    seen: set[str] = set()
    for item in result.evidence:
        aid = item.artifact_id
        if aid and aid not in seen and artifacts.exists(aid):
            seen.add(aid)
            refs.append(artifacts.ref_for(aid, mime="application/json"))
    journal_id = result.journal_artifact
    if journal_id and journal_id not in seen and artifacts.exists(journal_id):
        refs.append(artifacts.ref_for(journal_id, mime="application/x-ndjson"))
    return tuple(refs)


def _to_tool_result(artifacts: ArtifactStore, result: BoundedResult) -> ToolResult:
    refs = _collect_refs(artifacts, result)
    payload_data = {
        "answer": result.answer,
        "data": result.findings,
        "evidence": [item.to_dict() for item in result.evidence],
        "gaps": list(result.gaps),
        "journal_artifact_id": result.journal_artifact,
        "metrics": {
            "iterations": result.iterations,
            "tool_calls": result.tool_calls,
            "tokens_in": result.tokens_in,
            "tokens_out": result.tokens_out,
        },
    }
    if result.status is BoundedStatus.COMPLETED:
        return ToolResult(ok=True, data=payload_data, exit_code=0, artifacts=refs)
    if "cancelled" in result.unresolved:
        return ToolResult(
            ok=False,
            data=payload_data,
            error_code="cancelled",
            error_message="explore cancelled",
            artifacts=refs,
        )
    reason = "; ".join(result.unresolved) or result.status.value
    return ToolResult(
        ok=False,
        data=payload_data,
        error_code="tool_exception",
        error_message=f"explore {result.status.value}: {reason}",
        artifacts=refs,
    )


def _parse_namespaces(raw: Any) -> tuple[str, ...]:
    if raw is None:
        return ()
    if isinstance(raw, str) or not isinstance(raw, (list, tuple)):
        raise ValueError("namespaces must be a list of non-empty strings")
    out: list[str] = []
    for item in raw:
        if not isinstance(item, str) or not item.strip():
            raise ValueError("namespaces must contain non-empty strings")
        out.append(item.strip())
    return tuple(out)


def build_explore_bundle(
    model: ModelPort,
    artifacts: ArtifactStore,
    *,
    registry_getter: Callable[[], ToolRegistry],
    budget: BoundedBudget | None = None,
) -> ToolBundle:
    """把 BoundedExplorer 包装成可供 ToolRegistry 注册的 ToolBundle。"""
    base_budget = budget or BoundedBudget()
    spec = explore_tool_spec(timeout_s=float(base_budget.max_wall_s))

    def _run_tool(args: dict[str, Any], workspace: Path, timeout: float) -> ToolResult:
        raw_context = args.get("context")
        context = {} if raw_context is None else raw_context
        if not isinstance(context, dict):
            return ToolResult(ok=False, error_code="invalid_args", error_message="context must be a JSON object")
        try:
            namespaces = _parse_namespaces(args.get("namespaces"))
            task = BoundedTask(
                goal=str(args.get("goal") or ""),
                context=context,
                budget=_effective_budget(base_budget, timeout),
            )
            task.validate()
        except ValueError as exc:
            return ToolResult(ok=False, error_code="invalid_args", error_message=str(exc))
        explorer = BoundedExplorer(model, registry_getter(), artifacts, workspace=workspace)
        return _to_tool_result(
            artifacts,
            explorer.run(task, namespaces=namespaces, cancel=current_cancel_event()),
        )

    return ToolBundle(spec, _run_tool)
