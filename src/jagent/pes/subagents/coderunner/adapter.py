"""PES 适配层：把 CodeRunner 暴露为 ToolBundle 与 SubAgentProvider 能力。"""

from __future__ import annotations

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
from ...harness.registry import ToolBundle
from ...ports import ModelPort
from .contracts import CodeRunResult, CodeRunStatus, CodeRunTask, TaskBudget
from .env import LocalEphemeralEnv
from .runtime import CodeRunner, EnvFactory, guess_mime
from .workspace import collect_workspace_files

CODE_RUNNER_TOOL = "subagent.code_runner"
CODE_RUNNER_CAPABILITY = "code_runner"
CODE_RUNNER_ENTRYPOINT = "coderunner"

CODE_RUNNER_ARGS_SCHEMA: dict[str, Any] = {
    "type": "object",
    "required": ["goal"],
    "properties": {
        "goal": {
            "type": "string",
            "description": "需要在隔离 Python 沙箱中编写并执行代码完成的计算、数据分析或文件生成目标",
        },
        "inputs": {
            "type": "object",
            "description": "可选的上游结构化输入字典（自动挂载到沙箱 inputs/inputs.json）",
        },
    },
}

CODE_RUNNER_OBSERVATIONS: tuple[str, ...] = (
    "ok",
    "answer",
    "data",
    "output_files",
    "workspace_files",
    "journal_artifact_id",
    "metrics",
)

CODE_RUNNER_OBSERVATIONS_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "ok": {"type": "boolean"},
        "answer": {"type": "string"},
        "data": {"type": "object"},
        "output_files": {"type": "object"},
        "workspace_files": {"type": "array", "items": {"type": "string"}},
        "journal_artifact_id": {"type": "string"},
        "metrics": {
            "type": "object",
            "properties": {
                "turns": {"type": "integer"},
                "execs": {"type": "integer"},
                "tokens_in": {"type": "integer"},
                "tokens_out": {"type": "integer"},
            },
        },
    },
}


def coderunner_tool_spec(*, timeout_s: float = 120.0) -> ToolSpec:
    """构造 CodeRunner 对应的不可变 ToolSpec。"""
    return ToolSpec(
        name=CODE_RUNNER_TOOL,
        version="1",
        args_schema=CODE_RUNNER_ARGS_SCHEMA,
        side_effect=SideEffect.IRREVERSIBLE,
        idempotency=Idempotency.NONE,
        error_codes=("invalid_args", "tool_exception"),
        timeout_s=timeout_s,
        readonly=False,
        description=(
            "Run a bounded write-run-repair Python subagent inside a disposable sandbox; "
            "destroys the sandbox after persisting outputs and journal."
        ),
        observations=CODE_RUNNER_OBSERVATIONS,
        observation_provenance={
            "ok": Provenance.SELF_REPORTED,
            "answer": Provenance.DATA,
            "data": Provenance.DATA,
            "output_files": Provenance.DATA,
            "workspace_files": Provenance.DATA,
            "journal_artifact_id": Provenance.DATA,
            "metrics": Provenance.PROCESS,
        },
        observations_schema=CODE_RUNNER_OBSERVATIONS_SCHEMA,
    )


def coderunner_capability_entry() -> dict[str, Any]:
    """构造 SubAgentProvider 注册条目。"""
    return {
        "name": CODE_RUNNER_CAPABILITY,
        "entrypoint": CODE_RUNNER_ENTRYPOINT,
        "tools": (CODE_RUNNER_TOOL,),
        "description": "在独立临时 Python 沙箱内编写、运行并自修复代码，产出结构化结果与文件后自动销毁环境",
        "when_to_use": "多步数值计算、数据统计清洗、批量格式转换或生成报表/图表文件（不可逆，需人工审批）",
        "input_schema": CODE_RUNNER_ARGS_SCHEMA,
        "output_schema": {"type": "object", "properties": dict(CODE_RUNNER_OBSERVATIONS_SCHEMA["properties"])},
        "side_effect": SideEffect.IRREVERSIBLE.value,
    }


def _effective_budget(base: TaskBudget, timeout: float) -> TaskBudget:
    max_wall_s = min(float(base.max_wall_s), float(timeout)) if timeout > 0 else float(base.max_wall_s)
    exec_timeout_s = min(float(base.exec_timeout_s), max_wall_s)
    return TaskBudget(
        max_turns=base.max_turns,
        max_tokens=base.max_tokens,
        max_wall_s=max_wall_s,
        max_execs=base.max_execs,
        exec_timeout_s=exec_timeout_s,
        max_output_bytes=base.max_output_bytes,
    )


def _collect_artifact_refs(artifacts: ArtifactStore, result: CodeRunResult) -> tuple[ArtifactRef, ...]:
    refs: list[ArtifactRef] = []
    seen: set[str] = set()
    for rel_path, aid in result.output_files.items():
        if aid not in seen and artifacts.exists(aid):
            seen.add(aid)
            refs.append(artifacts.ref_for(aid, mime=guess_mime(rel_path)))
    for aid in result.output_artifacts:
        if aid not in seen and artifacts.exists(aid):
            seen.add(aid)
            refs.append(artifacts.ref_for(aid, mime="application/octet-stream"))
    journal_id = result.journal_artifact
    if journal_id and journal_id not in seen and artifacts.exists(journal_id):
        refs.append(artifacts.ref_for(journal_id, mime="application/x-ndjson"))
    return tuple(refs)


def _sync_outputs_to_workspace(
    artifacts: ArtifactStore,
    output_files: dict[str, str],
    workspace: Path,
) -> list[str]:
    synced: list[str] = []
    root = workspace.resolve()
    for raw_rel, aid in output_files.items():
        if not artifacts.exists(aid):
            continue
        rel = raw_rel.removeprefix("outputs/").lstrip("/")
        if not rel or Path(rel).is_absolute():
            continue
        target = (root / rel).resolve()
        if target != root and root not in target.parents:
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(artifacts.get_bytes(aid))
        synced.append(target.relative_to(root).as_posix())
    return sorted(synced)


def _to_tool_result(
    artifacts: ArtifactStore,
    run_result: CodeRunResult,
    *,
    workspace_files: list[str] | None = None,
) -> ToolResult:
    refs = _collect_artifact_refs(artifacts, run_result)
    payload_data = {
        "answer": run_result.answer,
        "data": run_result.output_data,
        "output_files": dict(run_result.output_files),
        "workspace_files": list(workspace_files or ()),
        "journal_artifact_id": run_result.journal_artifact,
        "metrics": {
            "turns": run_result.turns,
            "execs": run_result.execs,
            "tokens_in": run_result.tokens_in,
            "tokens_out": run_result.tokens_out,
        },
    }
    if run_result.status is CodeRunStatus.COMPLETED:
        return ToolResult(ok=True, data=payload_data, exit_code=0, artifacts=refs)
    if "cancelled" in run_result.unresolved:
        return ToolResult(
            ok=False,
            data=payload_data,
            error_code="cancelled",
            error_message="code_runner cancelled",
            artifacts=refs,
        )
    reason = "; ".join(run_result.unresolved) or run_result.status.value
    return ToolResult(
        ok=False,
        data=payload_data,
        error_code="tool_exception",
        error_message=f"code_runner {run_result.status.value}: {reason}",
        artifacts=refs,
    )


def build_coderunner_bundle(
    model: ModelPort,
    artifacts: ArtifactStore,
    *,
    env_factory: EnvFactory = LocalEphemeralEnv,
    budget: TaskBudget | None = None,
) -> ToolBundle:
    """把 CodeRunner 包装成可供 ToolRegistry 注册的 ToolBundle。"""
    runner = CodeRunner(model, artifacts, env_factory=env_factory)
    base_budget = budget or TaskBudget()
    spec = coderunner_tool_spec(timeout_s=float(base_budget.max_wall_s))

    def _run_tool(args: dict[str, Any], _workspace: Path, timeout: float) -> ToolResult:
        raw_inputs = args.get("inputs")
        inputs = {} if raw_inputs is None else raw_inputs
        if not isinstance(inputs, dict):
            return ToolResult(ok=False, error_code="invalid_args", error_message="inputs must be a JSON object")
        try:
            task = CodeRunTask(
                goal=str(args.get("goal") or ""),
                inputs=inputs,
                budget=_effective_budget(base_budget, timeout),
            )
            task.validate()
        except ValueError as exc:
            return ToolResult(ok=False, error_code="invalid_args", error_message=str(exc))
        seed_files = collect_workspace_files(_workspace)
        run_result = runner.run(task, cancel=current_cancel_event(), seed_files=seed_files)
        synced = (
            _sync_outputs_to_workspace(artifacts, dict(run_result.output_files), _workspace)
            if run_result.output_files
            else []
        )
        return _to_tool_result(artifacts, run_result, workspace_files=synced)

    return ToolBundle(spec, _run_tool)
