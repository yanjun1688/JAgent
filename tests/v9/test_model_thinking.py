"""DeepSeek / DashScope 思考开关与 reasoning_effort 适配及 400 降级测试。"""

from __future__ import annotations

import json
from typing import Any

import httpx

from jagent.pes.model import OpenAICompatibleModel, from_env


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
