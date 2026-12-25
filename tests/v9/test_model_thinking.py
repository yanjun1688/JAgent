"""DeepSeek / DashScope 思考开关与 reasoning_effort 适配及 400 降级测试。"""

from __future__ import annotations

import json
from typing import Any

import httpx
import pytest

from jagent.pes.capability import Capability, CapabilityCatalog
from jagent.pes.contracts import Step, StepOutcome
from jagent.pes.conversation_memory import ConversationTurn, compress_conversation
from jagent.pes.model import OpenAICompatibleModel, ScriptedModel, from_env, resolve_thinking_payload
from jagent.pes.planning import llm_plan, select_capabilities
from jagent.pes.summarize import llm_summary
from jagent.pes.types import FrozenPlan, PlanDraft, TaskDraft


def test_from_env_selects_thinking_param_by_provider() -> None:
    ds = from_env(
        {
            "LLM_BASE_URL": "https://api.deepseek.com",
            "LLM_API_KEY": "sk-test",
            "LLM_MODEL_NAME": "deepseek-flash",
            "LLM_DISABLE_THINKING": "1",
        }
    )
    assert ds is not None
    assert ds.extra == {"thinking": {"type": "disabled"}}

    dash = from_env(
        {
            "LLM_BASE_URL": "https://dashscope.aliyuncs.com/compatible-mode/v1",
            "LLM_API_KEY": "sk-test",
            "LLM_MODEL_NAME": "deepseek-v4.1-flash-1214",
            "LLM_DISABLE_THINKING": "1",
        }
    )
    assert dash is not None
    assert dash.extra == {"enable_thinking": False}

    effort = from_env(
        {
            "LLM_BASE_URL": "https://api.deepseek.com",
            "LLM_API_KEY": "sk-test",
            "LLM_MODEL_NAME": "deepseek-flash",
            "LLM_DISABLE_THINKING": "0",
            "LLM_REASONING_EFFORT": "low",
        }
    )
    assert effort is not None
    assert effort.extra == {"thinking": {"type": "enabled"}, "reasoning_effort": "low"}


def test_complete_strips_rejected_thinking_param_on_400_and_retries() -> None:
    seen_payloads: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        seen_payloads.append(body)
        if len(seen_payloads) == 1:
            return httpx.Response(400, json={"error": {"message": "unsupported parameter: thinking"}})
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"content": "ok"}}],
                "usage": {"prompt_tokens": 5, "completion_tokens": 2},
            },
        )

    model = OpenAICompatibleModel(
        base_url="https://api.deepseek.com",
        api_key="sk-test",
        model="deepseek-flash",
        extra={"thinking": {"type": "disabled"}},
        transport=httpx.MockTransport(handler),
    )
    reply = model.complete(system="sys", prompt="hi")
    assert reply.text == "ok"
    assert len(seen_payloads) == 2
    assert "thinking" in seen_payloads[0]
    assert "thinking" not in seen_payloads[1]
    assert "thinking" not in model.extra


def test_resolve_thinking_payload_and_per_call_routing_deepseek() -> None:
    seen_payloads: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen_payloads.append(json.loads(request.content.decode("utf-8")))
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"content": "ok"}}],
                "usage": {"prompt_tokens": 5, "completion_tokens": 2},
            },
        )

    model = from_env(
        {
            "LLM_BASE_URL": "https://api.deepseek.com",
            "LLM_API_KEY": "sk-test",
            "LLM_MODEL_NAME": "deepseek-flash",
            "LLM_DISABLE_THINKING": "0",
            "LLM_REASONING_EFFORT": "high",
        }
    )
    assert model is not None
    model.transport = httpx.MockTransport(handler)

    model.complete(system="sys", prompt="heavy", thinking="inherit")
    model.complete(system="sys", prompt="light", thinking="disabled")

    assert seen_payloads[0]["thinking"] == {"type": "enabled"}
    assert seen_payloads[0]["reasoning_effort"] == "high"
    assert seen_payloads[1]["thinking"] == {"type": "disabled"}
    assert "reasoning_effort" not in seen_payloads[1]


def test_per_call_disabled_dashscope_and_global_disable_veto() -> None:
    seen_payloads: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen_payloads.append(json.loads(request.content.decode("utf-8")))
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"content": "ok"}}],
                "usage": {"prompt_tokens": 5, "completion_tokens": 2},
            },
        )

    dash = from_env(
        {
            "LLM_BASE_URL": "https://dashscope.aliyuncs.com/compatible-mode/v1",
            "LLM_API_KEY": "sk-test",
            "LLM_MODEL_NAME": "qwen-max",
            "LLM_DISABLE_THINKING": "0",
            "LLM_REASONING_EFFORT": "medium",
        }
    )
    assert dash is not None
    dash.transport = httpx.MockTransport(handler)
    dash.complete(system="sys", prompt="light", thinking="disabled")
    assert seen_payloads[0]["enable_thinking"] is False
    assert "reasoning_effort" not in seen_payloads[0]

    # 全局关闭一票否决：即使调用方传 enabled 也不得开启思考
    ds_disabled = from_env(
        {
            "LLM_BASE_URL": "https://api.deepseek.com",
            "LLM_API_KEY": "sk-test",
            "LLM_MODEL_NAME": "deepseek-flash",
            "LLM_DISABLE_THINKING": "1",
        }
    )
    assert ds_disabled is not None
    ds_disabled.transport = httpx.MockTransport(handler)
    ds_disabled.complete(system="sys", prompt="heavy", thinking="enabled")
    assert seen_payloads[1]["thinking"] == {"type": "disabled"}


def test_tiered_thinking_escape_hatch_and_validation() -> None:
    seen_payloads: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen_payloads.append(json.loads(request.content.decode("utf-8")))
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"content": "ok"}}],
                "usage": {"prompt_tokens": 5, "completion_tokens": 2},
            },
        )

    model = from_env(
        {
            "LLM_BASE_URL": "https://api.deepseek.com",
            "LLM_API_KEY": "sk-test",
            "LLM_MODEL_NAME": "deepseek-flash",
            "LLM_DISABLE_THINKING": "0",
            "LLM_REASONING_EFFORT": "high",
            "JAGENT_LLM_TIERED_THINKING": "0",
        }
    )
    assert model is not None
    model.transport = httpx.MockTransport(handler)
    model.complete(system="sys", prompt="light", thinking="disabled")
    assert seen_payloads[0]["thinking"] == {"type": "enabled"}
    assert seen_payloads[0]["reasoning_effort"] == "high"

    with pytest.raises(ValueError, match="thinking"):
        resolve_thinking_payload(
            "https://api.deepseek.com",
            {},
            thinking="turbo",  # type: ignore[arg-type]
            tiered_thinking=True,
            rejected_keys=set(),
        )

    scripted = ScriptedModel(["ok"])
    with pytest.raises(ValueError, match="thinking"):
        scripted.complete(system="sys", prompt="hi", thinking="turbo")  # type: ignore[arg-type]


def test_per_call_400_fallback_remembers_rejected_key() -> None:
    seen_payloads: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        seen_payloads.append(body)
        if len(seen_payloads) == 1:
            return httpx.Response(400, json={"error": {"message": "unknown field: thinking"}})
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"content": "ok"}}],
                "usage": {"prompt_tokens": 5, "completion_tokens": 2},
            },
        )

    # self.extra 为空，但 per-call thinking="disabled" 注入了 thinking
    model = OpenAICompatibleModel(
        base_url="https://api.deepseek.com",
        api_key="sk-test",
        model="deepseek-flash",
        extra={},
        transport=httpx.MockTransport(handler),
    )
    assert model.complete(system="sys", prompt="1", thinking="disabled").text == "ok"
    assert model.complete(system="sys", prompt="2", thinking="disabled").text == "ok"
    assert len(seen_payloads) == 3
    assert "thinking" in seen_payloads[0]
    assert "thinking" not in seen_payloads[1]
    assert "thinking" not in seen_payloads[2]


def test_stage_callers_pass_expected_thinking_modes() -> None:
    cap = Capability(
        name="fs.read",
        provider="local",
        description="read file",
        when_to_use="read file",
        tools=("fs.read",),
        input_schema={"type": "object", "properties": {"path": {"type": "string"}}},
    )
    catalog = CapabilityCatalog([cap])

    # 1. tool_select -> disabled; 2. planning -> inherit
    m_plan = ScriptedModel(
        [
            {"kind": "select", "names": ["fs.read"]},
            {
                "kind": "plan",
                "rationale": "read",
                "tasks": [{"key": "t1", "capability": "fs.read", "args": {"path": "a.txt"}}],
            },
        ]
    )
    selected = select_capabilities(m_plan, catalog, "读 a.txt", max_selected=5, summary_chars=80)
    assert selected == ("fs.read",)
    plan = llm_plan(m_plan, catalog, "读 a.txt", max_steps=5)
    assert plan is not None
    assert m_plan.thinking_modes == ["disabled", "inherit"]

    # 3. summarizing -> disabled
    m_sum = ScriptedModel([{"conclusion": "已读取", "reasons": [{"text": "t1 成功", "kind": "sourced", "ref": "step:t1"}]}])
    frozen = FrozenPlan(
        draft=PlanDraft(tasks=(TaskDraft(key="t1", capability="fs.read", args={"path": "a.txt"}),)),
        steps=(Step(id="t1", tool="fs.read", args={"path": "a.txt"}),),
        capability_snapshot={"fs.read": cap},
        tool_snapshot=(),
        tool_snapshot_hash="h1",
        version=1,
        digest="d1" * 16,
        frozen_at=0.0,
    )
    summary = llm_summary(m_sum, frozen, {"t1": StepOutcome(ok=True, observations={"ok": True})})
    assert summary.conclusion == "已读取"
    assert m_sum.thinking_modes == ["disabled"]

    # 4. conversation_compact -> disabled
    m_conv = ScriptedModel([{"summary": "摘要", "facts": []}])
    update, _ = compress_conversation(
        m_conv,
        None,
        [ConversationTurn(request_id="r1", user_text="hi", assistant_text="hello", end_seq=2)],
        through_seq=2,
    )
    assert update is not None
    assert m_conv.thinking_modes == ["disabled"]
