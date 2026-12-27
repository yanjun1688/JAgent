"""TDD：Plan B — Planner 自主按需拉取工具 Schema（request_capabilities / discover）。"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from jagent.pes.capability import CapabilityCatalog
from jagent.pes.contracts import EventType
from jagent.pes.model import ModelReply, ScriptedModel, ToolCall
from jagent.pes.pipeline import RequestSpec
from jagent.pes.planning import llm_plan
from jagent.pes.ports import ModelPort, ToolCallingModelPort
from jagent.pes.types import Capability
from jagent.pes.wiring import build_pes


class _ToolCallingStub(ToolCallingModelPort):
    def __init__(self, replies: list[ModelReply]) -> None:
        self._replies = list(replies)
        self.calls: list[dict[str, Any]] = []

    def complete(self, *, system: str, prompt: str, temperature: float = 0.0) -> ModelReply:
        raise AssertionError("expected complete_messages")

    def complete_messages(
        self,
        *,
        messages: list[dict[str, Any]],
        tools: Any = (),
        tool_choice: Any = "auto",
        temperature: float = 0.0,
        max_tokens: int | None = None,
        thinking: str | None = None,
    ) -> ModelReply:
        self.calls.append({"messages": messages, "tools": tools, "tool_choice": tool_choice})
        return self._replies.pop(0)


class _RecordingModel(ModelPort):
    def __init__(self, responses: list[Any]) -> None:
        self._inner = ScriptedModel(responses)
        self.prompts: list[str] = []

    def complete(
        self,
        *,
        system: str,
        prompt: str,
        temperature: float = 0.0,
        **kwargs: Any,
    ) -> ModelReply:
        self.prompts.append(prompt)
        return self._inner.complete(system=system, prompt=prompt, temperature=temperature, **kwargs)


def _ext_cap(name: str, *, secret: str = "EXT_SCHEMA_SECRET") -> Capability:
    return Capability(
        name=name,
        provider="external",
        description=f"desc {name}",
        when_to_use=f"当需要 {name} 时使用",
        tools=(f"{name}.tool",),
        input_schema={"type": "object", "properties": {"query": {"type": "string", "description": secret}}},
        output_schema={"type": "object", "properties": {"data": {"type": "string"}}},
    )


def _add_external_catalog(app: Any, count: int = 20) -> None:
    for i in range(count):
        app.catalog.add(_ext_cap(f"mcp_item_{i:02d}", secret=f"SECRET_ITEM_{i:02d}"))


def test_llm_plan_parses_request_capabilities_tool_call() -> None:
    catalog = CapabilityCatalog([_ext_cap("mcp_item_00")])
    stub = _ToolCallingStub(
        [
            ModelReply(
                text="",
                tool_calls=(
                    ToolCall(
                        id="tc_1",
                        name="request_capabilities",
                        arguments=json.dumps({"names": ["mcp_item_00", "mcp_item_00"], "reason": "需要查数据"}),
                    ),
                ),
            )
        ]
    )
    res = llm_plan(stub, catalog, "查数据", max_steps=5)
    assert res is not None
    assert res.kind == "discover"
    assert res.requested_capabilities == ("mcp_item_00",)


def test_llm_plan_parses_json_discover_reply(monkeypatch: object) -> None:
    assert hasattr(monkeypatch, "setenv")
    monkeypatch.setenv("JAGENT_PLANNING_STRUCTURED", "0")  # type: ignore[operator]
    catalog = CapabilityCatalog([_ext_cap("mcp_item_00")])
    model = ScriptedModel([{"kind": "discover", "names": ["mcp_item_00", "mcp_item_00"], "reason": "需要它"}])
    res = llm_plan(model, catalog, "查数据", max_steps=5)
    assert res is not None
    assert res.kind == "discover"
    assert res.requested_capabilities == ("mcp_item_00",)


def test_pipeline_followup_with_memory_discovers_external_tool_on_demand(
    tmp_path: Path, monkeypatch: object
) -> None:
    assert hasattr(monkeypatch, "setenv")
    monkeypatch.setenv("JAGENT_PLANNING_STRUCTURED", "0")  # type: ignore[operator]

    model = _RecordingModel(
        [
            # 第 1 跳：Planner 看到记忆 + 轻量索引里的 exa_web_search_exa，自主按需拉取
            json.dumps({"kind": "discover", "names": ["exa_web_search_exa"], "reason": "需要查西昌房价"}),
            # 第 2 跳：拿到完整 schema 后，用核心工具或已展开能力生成计划
            json.dumps(
                {
                    "kind": "plan",
                    "rationale": "列出工作区核对并完成规划",
                    "tasks": [{"key": "t1", "capability": "fs_list", "args": {"path": "."}, "depends_on": []}],
                },
                ensure_ascii=False,
            ),
            "已结合西昌邛海周边住宿偏好完成预算说明。",
        ]
    )
    app = build_pes(tmp_path, model=model, with_mcp=False)
    try:
        _add_external_catalog(app, count=18)
        app.catalog.add(_ext_cap("exa_web_search_exa", secret="EXA_FULL_SCHEMA_SECRET"))
        app.observed_schemas.record("exa_web_search_exa.tool", {"results": [{"title": "邛海客栈"}]})
        app.state.session_put("s_followup", {"last_conclusion": "上一轮推荐了西昌邛海周边民宿"})

        outcome = app.pipeline.handle(
            RequestSpec(text="我打算住三个晚上，告诉我大概需要多少钱", session_id="s_followup")
        )
        assert outcome.status == "completed", outcome

        # 第 1 跳必须同时看到会话记忆与未展开的 exa_web_search_exa 轻量索引（不含完整 schema）
        hop1 = model.prompts[0]
        assert "西昌邛海周边民宿" in hop1
        assert "exa_web_search_exa" in hop1
        assert "EXA_FULL_SCHEMA_SECRET" not in hop1

        # 第 2 跳必须展开 exa_web_search_exa 的完整 schema 与 observed_schemas，且从剩余索引移除
        hop2 = model.prompts[1]
        assert "EXA_FULL_SCHEMA_SECRET" in hop2
        assert "exa_web_search_exa.tool" in hop2
    finally:
        app.close()


def test_pipeline_discover_is_bounded_and_converges(tmp_path: Path, monkeypatch: object) -> None:
    assert hasattr(monkeypatch, "setenv")
    monkeypatch.setenv("JAGENT_PLANNING_STRUCTURED", "0")  # type: ignore[operator]

    repeated = json.dumps({"kind": "discover", "names": ["mcp_item_00"], "reason": "always ask"})
    model = _RecordingModel([repeated, repeated, repeated, repeated, repeated])
    app = build_pes(tmp_path, model=model, with_mcp=False)
    try:
        _add_external_catalog(app, count=20)
        outcome = app.pipeline.handle(RequestSpec(text="死循环拉取测试", session_id="s_discover_bound"))
        assert outcome.status == "failed"
        assert outcome.reasons == ("plan_unavailable",)
        assert any("discover_exhausted" in p for p in model.prompts[1:])
    finally:
        app.close()


def test_pipeline_core_task_runs_in_single_planning_call(tmp_path: Path, monkeypatch: object) -> None:
    assert hasattr(monkeypatch, "setenv")
    monkeypatch.setenv("JAGENT_PLANNING_STRUCTURED", "0")  # type: ignore[operator]

    model = _RecordingModel(
        [
            json.dumps(
                {
                    "kind": "plan",
                    "rationale": "只用核心能力列出目录",
                    "tasks": [{"key": "t1", "capability": "fs_list", "args": {"path": "."}, "depends_on": []}],
                }
            ),
            "已列出目录。",
        ]
    )
    app = build_pes(tmp_path, model=model, with_mcp=False)
    try:
        _add_external_catalog(app, count=20)
        outcome = app.pipeline.handle(RequestSpec(text="列出当前目录", session_id="s_core_1hop"))
        assert outcome.status == "completed", outcome
        calls = [e for e in app.store.read(run_id=outcome.request_id) if e.type is EventType.MODEL_CALLED]
        # 1 次 planning + 1 次 summarizing（没有前置 tool_select）
        assert [c.payload["purpose"] for c in calls] == ["planning", "summarizing"]
    finally:
        app.close()
