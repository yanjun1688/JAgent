"""S6 TDD：外层规划 Structured Outputs（submit_plan / ask_clarify + tool_choice 400 自动降级）。"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from typing import Any

import httpx
import pytest

from jagent.pes.capability import CapabilityCatalog
from jagent.pes.model import OpenAICompatibleModel
from jagent.pes.planning import PLANNING_TOOLS, llm_plan
from jagent.pes.ports import ModelReply, ThinkingMode, ToolCall
from jagent.pes.types import Capability


def _sample_catalog() -> CapabilityCatalog:
    return CapabilityCatalog(
        (
            Capability(
                name="fs_read",
                provider="fs",
                description="读取工作区文件",
                when_to_use="读取工作区文件",
                tools=("fs.read",),
                input_schema={"type": "object", "properties": {"path": {"type": "string"}}, "required": ["path"]},
                paradigm="flow",
            ),
            Capability(
                name="fs_list",
                provider="fs",
                description="列出目录",
                when_to_use="列出目录",
                tools=("fs.list",),
                input_schema={"type": "object", "properties": {"path": {"type": "string"}}},
                paradigm="flow",
            ),
        )
    )


class _StubToolPlanningModel:
    def __init__(self, reply: ModelReply) -> None:
        self.reply = reply
        self.complete_calls = 0
        self.message_calls: list[dict[str, Any]] = []

    def complete(
        self,
        *,
        system: str,
        prompt: str,
        temperature: float = 0.0,
        thinking: ThinkingMode = "inherit",
    ) -> ModelReply:
        self.complete_calls += 1
        return self.reply

    def complete_messages(
        self,
        *,
        messages: Sequence[Mapping[str, Any]],
        tools: Sequence[Mapping[str, Any]] | None = None,
        tool_choice: str | Mapping[str, Any] | None = None,
        temperature: float = 0.0,
        thinking: ThinkingMode = "inherit",
    ) -> ModelReply:
        self.message_calls.append(
            {
                "messages": list(messages),
                "tools": list(tools or ()),
                "tool_choice": tool_choice,
                "temperature": temperature,
                "thinking": thinking,
            }
        )
        return self.reply


def test_llm_plan_uses_submit_plan_tool_call() -> None:
    reply = ModelReply(
        text="",
        tool_calls=(
            ToolCall(
                id="call_1",
                name="submit_plan",
                arguments=json.dumps(
                    {
                        "rationale": "先列目录再读取",
                        "needs_more_epochs": True,
                        "tasks": [
                            {"key": "t1", "capability": "fs_list", "args": {"path": "."}, "depends_on": []},
                            {"key": "t2", "capability": "fs_read", "args": {"path": "a.txt"}, "depends_on": ["t1"]},
                        ],
                    },
                    ensure_ascii=False,
                ),
            ),
        ),
    )
    model = _StubToolPlanningModel(reply)
    res = llm_plan(model, _sample_catalog(), "读取 a.txt", max_steps=4)

    assert res is not None
    assert res.kind == "plan"
    assert res.plan is not None
    assert res.plan.needs_more_epochs is True
    assert [t.capability for t in res.plan.tasks] == ["fs_list", "fs_read"]
    assert res.plan.tasks[1].depends_on == ("t1",)
    assert model.complete_calls == 0
    assert len(model.message_calls) == 1
    assert model.message_calls[0]["tool_choice"] == "required"
    assert model.message_calls[0]["tools"] == list(PLANNING_TOOLS)


def test_llm_plan_uses_ask_clarify_tool_call() -> None:
    reply = ModelReply(
        text="",
        tool_calls=(
            ToolCall(
                id="call_2",
                name="ask_clarify",
                arguments=json.dumps({"question": "你要读取哪个文件？", "options": ["a.txt", "b.txt"]}),
            ),
        ),
    )
    model = _StubToolPlanningModel(reply)
    res = llm_plan(model, _sample_catalog(), "帮我读文件", max_steps=4)

    assert res is not None
    assert res.kind == "clarify"
    assert res.clarify is not None
    assert res.clarify.question == "你要读取哪个文件？"
    assert res.clarify.options == ("a.txt", "b.txt")


def test_llm_plan_falls_back_to_text_json_when_tool_calls_empty() -> None:
    reply = ModelReply(
        text=json.dumps(
            {
                "kind": "plan",
                "rationale": "文本兜底",
                "tasks": [{"key": "t1", "capability": "fs_read", "args": {"path": "notes.txt"}, "depends_on": []}],
            },
            ensure_ascii=False,
        ),
        tool_calls=(),
    )
    model = _StubToolPlanningModel(reply)
    res = llm_plan(model, _sample_catalog(), "读 notes.txt", max_steps=4)

    assert res is not None
    assert res.kind == "plan"
    assert res.plan is not None
    assert res.plan.tasks[0].args == {"path": "notes.txt"}


def test_llm_plan_respects_escape_hatch_env_var(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("JAGENT_PLANNING_STRUCTURED", "0")
    reply = ModelReply(
        text=json.dumps(
            {
                "kind": "plan",
                "rationale": "逃生开关走文本",
                "tasks": [{"key": "t1", "capability": "fs_list", "args": {"path": "."}, "depends_on": []}],
            },
            ensure_ascii=False,
        )
    )
    model = _StubToolPlanningModel(reply)
    res = llm_plan(model, _sample_catalog(), "列目录", max_steps=4)

    assert res is not None
    assert res.kind == "plan"
    assert model.complete_calls == 1
    assert model.message_calls == []


def test_openai_model_strips_rejected_tool_choice_on_400() -> None:
    seen_payloads: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        seen_payloads.append(body)
        if "tool_choice" in body:
            return httpx.Response(400, json={"error": {"message": "tool_choice=required is not supported"}})
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "message": {
                            "content": "",
                            "tool_calls": [
                                {
                                    "id": "tc_1",
                                    "type": "function",
                                    "function": {
                                        "name": "submit_plan",
                                        "arguments": json.dumps(
                                            {
                                                "rationale": "ok",
                                                "tasks": [
                                                    {
                                                        "key": "t1",
                                                        "capability": "fs_list",
                                                        "args": {"path": "."},
                                                    }
                                                ],
                                            }
                                        ),
                                    },
                                }
                            ],
                        }
                    }
                ],
                "usage": {"prompt_tokens": 10, "completion_tokens": 5},
            },
        )

    model = OpenAICompatibleModel(
        base_url="https://mock.local/v1",
        api_key="test",
        model="mock-model",
        transport=httpx.MockTransport(handler),
    )
    reply1 = model.complete_messages(
        messages=[{"role": "user", "content": "hi"}],
        tools=PLANNING_TOOLS,
        tool_choice="required",
    )
    assert len(reply1.tool_calls) == 1
    assert len(seen_payloads) == 2
    assert "tool_choice" in seen_payloads[0]
    assert "tool_choice" not in seen_payloads[1]

    # 第二次调用应已记住不再携带 tool_choice
    model.complete_messages(
        messages=[{"role": "user", "content": "hi again"}],
        tools=PLANNING_TOOLS,
        tool_choice="required",
    )
    assert len(seen_payloads) == 3
    assert "tool_choice" not in seen_payloads[2]
