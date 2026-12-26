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
    m_sum = ScriptedModel(
        [{"conclusion": "已读取", "reasons": [{"text": "t1 成功", "kind": "sourced", "ref": "step:t1"}]}]
    )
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


def test_cached_tokens_parsed_for_deepseek_and_openai_usage() -> None:
    usages: list[dict[str, Any]] = [
        {"prompt_tokens": 1000, "completion_tokens": 20, "prompt_cache_hit_tokens": 850},
        {"prompt_tokens": 1000, "completion_tokens": 20, "prompt_tokens_details": {"cached_tokens": 600}},
        {"prompt_tokens": 1000, "completion_tokens": 20},
    ]

    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={"choices": [{"message": {"content": "ok"}}], "usage": usages.pop(0)},
        )

    model = OpenAICompatibleModel(
        base_url="https://api.deepseek.com",
        api_key="sk-test",
        model="deepseek-flash",
        transport=httpx.MockTransport(handler),
    )
    assert model.complete(system="sys", prompt="1").tokens_cached == 850
    assert model.complete(system="sys", prompt="2").tokens_cached == 600
    assert model.complete(system="sys", prompt="3").tokens_cached == 0


def test_prompt_prefix_stability_for_tool_select_and_planning() -> None:
    cap_a = Capability(
        name="alpha",
        provider="external",
        description="alpha desc",
        when_to_use="alpha tool",
        tools=("ext.alpha",),
        input_schema={"type": "object", "properties": {"q": {"type": "string"}}},
    )
    cap_b = Capability(
        name="beta",
        provider="external",
        description="beta desc",
        when_to_use="beta tool",
        tools=("ext.beta",),
        input_schema={"type": "object", "properties": {"id": {"type": "integer"}}},
    )
    cat_1 = CapabilityCatalog([cap_b, cap_a])
    cat_2 = CapabilityCatalog([cap_a, cap_b])

    m_sel_1 = ScriptedModel([{"kind": "select", "names": ["alpha"]}])
    m_sel_2 = ScriptedModel([{"kind": "select", "names": ["beta"]}])
    select_capabilities(m_sel_1, cat_1, "查茅台", max_selected=5, summary_chars=80)
    select_capabilities(m_sel_2, cat_2, "查比亚迪", max_selected=5, summary_chars=80)

    sys1, prompt1 = m_sel_1.calls[0]
    sys2, prompt2 = m_sel_2.calls[0]
    assert sys1 == sys2
    assert prompt1.split("\n\n## 用户目标", 1)[0] == prompt2.split("\n\n## 用户目标", 1)[0]

    m_plan_1 = ScriptedModel([{"kind": "plan", "rationale": "r1", "tasks": []}])
    m_plan_2 = ScriptedModel([{"kind": "plan", "rationale": "r2", "tasks": []}])
    llm_plan(m_plan_1, cat_1, "查茅台", max_steps=5)
    llm_plan(m_plan_2, cat_2, "查比亚迪", max_steps=5, retry_issues=[{"code": "bad", "detail": "fix"}])

    psys1, pprompt1 = m_plan_1.calls[0]
    psys2, pprompt2 = m_plan_2.calls[0]
    assert psys1 == psys2
    assert pprompt1.split("任务数上限：5", 1)[0] == pprompt2.split("任务数上限：5", 1)[0]


def test_thinking_enabled_raises_max_tokens_and_retries_on_reasoning_exhaustion() -> None:
    import httpx

    from jagent.pes.model import THINKING_MIN_MAX_TOKENS, OpenAICompatibleModel

    captured_payloads: list[dict[str, object]] = []

    def _handler(request: httpx.Request) -> httpx.Response:
        import json

        body = json.loads(request.content.decode("utf-8"))
        captured_payloads.append(body)
        if len(captured_payloads) == 1:
            return httpx.Response(
                200,
                json={
                    "choices": [{"message": {"role": "assistant", "content": "", "reasoning_content": "too long..."}}],
                    "usage": {"prompt_tokens": 100, "completion_tokens": 8192},
                },
            )
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"role": "assistant", "content": "recovered answer"}}],
                "usage": {"prompt_tokens": 100, "completion_tokens": 20},
            },
        )

    model = OpenAICompatibleModel(
        base_url="https://api.deepseek.com/v1",
        api_key="sk-test",
        model="deepseek-chat",
        max_tokens=2048,
        transport=httpx.MockTransport(_handler),
    )
    reply = model.complete_messages(messages=[{"role": "user", "content": "hi"}], thinking="enabled")
    assert reply.text == "recovered answer"
    assert len(captured_payloads) == 2
    assert int(captured_payloads[0]["max_tokens"]) >= THINKING_MIN_MAX_TOKENS  # type: ignore[arg-type]
    assert captured_payloads[0].get("thinking") == {"type": "enabled"}
    assert captured_payloads[1].get("thinking") == {"type": "disabled"}


def test_llm_summary_accepts_free_long_markdown() -> None:
    long_md = "# 蒙自 5 日行程与预算\n\n" + ("- 行程明细：南湖公园散步与高铁换乘方案。\n" * 60)
    assert len(long_md) > 1000
    m = ScriptedModel([long_md])
    frozen = FrozenPlan(
        draft=PlanDraft(tasks=(TaskDraft(key="t1", capability="amap.maps_weather", args={"city": "蒙自"}),)),
        steps=(Step(id="t1", tool="amap.maps_weather", args={"city": "蒙自"}),),
        capability_snapshot={},
        tool_snapshot=(),
        tool_snapshot_hash="h1",
        version=1,
        digest="d1" * 16,
        frozen_at=0.0,
    )
    summary = llm_summary(m, frozen, {"t1": StepOutcome(ok=True, observations={"ok": True})})
    assert summary.generated_by == "llm"
    assert len(summary.conclusion) > 1000
    assert any(r.kind == "sourced" and r.ref == "step:t1" for r in summary.reasons)
