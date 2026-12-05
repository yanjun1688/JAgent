"""V8 测试平台 · LLM 结构化输出公共层。

统一处理：模型不可用、额度耗尽、JSON 解析失败。
"""

from __future__ import annotations

import json
import re
from typing import Any

from ..agent.model import ModelCallFailed
from ..ports import ModelPort, ModelUnavailable
from .designer import ModelQuotaExceededError

_QUOTA_STATUS = {401, 402, 403, 429}
_QUOTA_WORDS = ("quota", "insufficient", "balance", "rate limit", "too many requests", "额度", "余额")


class ModelUnavailableError(RuntimeError):
    code = "model_unavailable"


class LLMJsonError(RuntimeError):
    code = "llm_json_invalid"


def _extract_json(text: str) -> dict[str, Any]:
    stripped = text.strip()
    if stripped.startswith("```"):
        stripped = re.sub(r"^```(?:json)?\s*", "", stripped)
        stripped = re.sub(r"\s*```$", "", stripped)
    try:
        data = json.loads(stripped)
    except ValueError:
        start = stripped.find("{")
        end = stripped.rfind("}")
        if start < 0 or end <= start:
            raise LLMJsonError("模型没有返回 JSON 对象。") from None
        try:
            data = json.loads(stripped[start : end + 1])
        except ValueError as exc:
            raise LLMJsonError(f"模型返回的 JSON 不合法：{exc}") from exc
    if not isinstance(data, dict):
        raise LLMJsonError("模型返回的 JSON 顶层不是对象。")
    return data


def _quota(exc: ModelCallFailed) -> bool:
    return exc.status_code in _QUOTA_STATUS or any(word in str(exc.body or "").lower() for word in _QUOTA_WORDS)


def complete_json(
    model: ModelPort | None,
    *,
    system: str,
    prompt: str,
) -> dict[str, Any]:
    if model is None:
        raise ModelUnavailableError("没有配置模型。")
    try:
        reply = model.complete(system=system, prompt=prompt, temperature=0.0)
    except ModelUnavailable as exc:
        raise ModelUnavailableError("模型不可用。") from exc
    except ModelCallFailed as exc:
        if _quota(exc):
            raise ModelQuotaExceededError(str(exc)) from exc
        raise LLMJsonError(f"模型调用失败：{exc}") from exc
    return _extract_json(reply.text)


__all__ = ["LLMJsonError", "ModelUnavailableError", "complete_json"]
