"""不可逆工具超时禁止盲目 transient 重试 + MCP 客户端超时对齐测试。"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from jagent.pes.adapters.mcp import MCPClient, _build_tool
from jagent.pes.commitment import decide
from jagent.pes.contracts import FailureClass, SideEffect, Step, ToolResult, ToolSpec
from jagent.pes.execute import Execution
from jagent.pes.harness.artifacts import ArtifactStore
from jagent.pes.harness.contract_snapshot import snapshot as snapshot_tools
from jagent.pes.harness.executor import Executor
from jagent.pes.harness.registry import ToolBundle, ToolRegistry
from jagent.pes.harness.store import EventStore
from jagent.pes.harness.verify import Verifier
from jagent.pes.harness.writer import Writer
from jagent.pes.types import Capability, CommitmentPolicy, Decision, FrozenPlan, PlanDraft, TaskDraft


def test_commitment_decide_forbids_transient_retry_when_disabled() -> None:
    info = decide(
        policy=CommitmentPolicy(),
        graph={"t1": set()},
        step_id="t1",
        failure=FailureClass.TRANSIENT,
        attempt=1,
        error_code="timeout",
        allow_transient_retry=False,
    )
    assert info.decision == Decision.REPLAN.value


def test_irreversible_tool_timeout_triggers_replan_without_3x_retry(tmp_path: Path, monkeypatch) -> None:
    calls = 0

    def timeout_fn(args: dict[str, Any], workspace: Path, timeout: float) -> ToolResult:
        nonlocal calls
        calls += 1
        return ToolResult(ok=False, error_code="timeout", error_message="timed out")

    spec = ToolSpec(
        name="ego.ego_eval",
        version="1",
        args_schema={"type": "object"},
        side_effect=SideEffect.IRREVERSIBLE,
        error_codes=("timeout",),
    )
    reg = ToolRegistry([ToolBundle(spec=spec, fn=timeout_fn)])
    store = EventStore(tmp_path / "events.db")
    try:
        cap = Capability(
            name="ego_ego_eval",
            provider="ego",
            description="eval",
            when_to_use="eval",
            tools=("ego.ego_eval",),
            input_schema={"type": "object"},
            paradigm="flow",
            side_effect="irreversible",
        )
        plan = FrozenPlan(
            draft=PlanDraft(tasks=(TaskDraft(key="t1", capability="ego_ego_eval"),)),
            steps=(Step(id="t1", tool="ego.ego_eval", args={}),),
            capability_snapshot={"ego_ego_eval": cap},
            tool_snapshot=(spec,),
            tool_snapshot_hash=snapshot_tools([spec]),
            version=1,
            digest="d",
            frozen_at=0.0,
        )
        writer = Writer(store, "s1")
        monkeypatch.setattr(writer, "tool_snapshot", lambda _rid: plan.tool_snapshot_hash)
        execution = Execution(
            executor=Executor(reg, ArtifactStore(tmp_path / "artifacts"), writer, workspace=tmp_path / "ws"),
            verifier=Verifier(),
            registry=reg,
            writer=writer,
            policy=CommitmentPolicy(max_retries_transient=3),
            auto_approve=("ego.ego_eval",),
        )
        outcome = execution.run("r1", plan)
        assert calls == 1
        assert outcome.replan_for is not None
        assert outcome.replan_for.decision == Decision.REPLAN.value
    finally:
        store.close()


def test_mcp_tool_aligns_http_timeout_with_arg_timeout_s(tmp_path: Path, monkeypatch) -> None:
    client = MCPClient("http://127.0.0.1:8932/mcp")
    seen_timeouts: list[float | None] = []

    def fake_call(name: str, arguments: dict[str, Any], *, timeout: float | None = None) -> dict[str, Any]:
        seen_timeouts.append(timeout)
        return {"isError": False, "content": [{"type": "text", "text": "ok"}]}

    monkeypatch.setattr(client, "call", fake_call)
    _spec, fn = _build_tool(
        client,
        "ego",
        {"name": "ego_eval", "description": "eval", "sideEffect": "irreversible", "inputSchema": {"type": "object"}},
    )
    res = fn({"script": "1", "timeout_s": 120.0}, tmp_path, 60.0)
    assert res.ok is True
    assert seen_timeouts == [130.0]
