"""V8 测试平台 · LLM 文档解析 fallback。

用于非 OpenAPI/Swagger/Postman 的说明性文档（Markdown/纯文本）：
LLM 只产出 OperationIndex 候选，不执行、不判定；解析结果仍由人 review。
"""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Any

from ..agent.model import ModelCallFailed
from ..ports import ModelPort, ModelUnavailable
from .designer import ModelQuotaExceededError
from .specs import SpecError, save_parsed_spec

_MAX_CONTENT_CHARS = 30_000
_METHODS = {"GET", "HEAD", "OPTIONS", "POST", "PUT", "PATCH", "DELETE"}
_SYSTEM = """你是接口文档解析器。只输出严格 JSON，不要 Markdown，不要解释。
从文档中提取真实存在的 HTTP 接口，不要发明接口。
JSON 形状：
{"summary":{"title":"...","version":"","description":""},"operations":[{"operation_id":"snake_case","method":"GET","path":"/api/v1/...","summary":"...","parameters":[],"request_schema":null,"responses":{"200":{"description":""}}}]}
约束：method 只能是 GET/HEAD/OPTIONS/POST/PUT/PATCH/DELETE；path 必须以 / 开头；operation_id 唯一。
如果文档明确需要登录/Authorization/Bearer，operation.security 填 [{"BearerAuth":[]}]；公开接口填 []。
如果文档没有明确接口，返回 {"summary":{},"operations":[]}，不要猜。"""


class LLMSpecError(SpecError):
    pass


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
            raise LLMSpecError("LLM 没有返回 JSON 对象。") from None
        try:
            data = json.loads(stripped[start : end + 1])
        except ValueError as exc:
            raise LLMSpecError(f"LLM 返回的 JSON 不合法：{exc}") from exc
    if not isinstance(data, dict):
        raise LLMSpecError("LLM 返回的 JSON 顶层不是对象。")
    return data


def _validate_operations(raw: Any) -> list[dict[str, Any]]:
    if not isinstance(raw, list):
        raise LLMSpecError("LLM 返回的 operations 不是数组。")
    used: set[str] = set()
    operations: list[dict[str, Any]] = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        method = str(item.get("method") or "").upper()
        path = str(item.get("path") or "").strip()
        operation_id = str(item.get("operation_id") or "").strip().lower()
        if method not in _METHODS or not path.startswith("/") or not operation_id:
            continue
        operation_id = re.sub(r"[^a-z0-9]+", "_", operation_id).strip("_") or f"op_{len(operations)}"
        while operation_id in used:
            operation_id += "_2"
        used.add(operation_id)
        operations.append(
            {
                "operation_id": operation_id,
                "original_operation_id": operation_id,
                "method": method,
                "path": path,
                "summary": str(item.get("summary") or ""),
                "parameters": item.get("parameters") if isinstance(item.get("parameters"), list) else [],
                "request_schema": item.get("request_schema") if isinstance(item.get("request_schema"), dict) else None,
                "responses": item.get("responses") if isinstance(item.get("responses"), dict) else {},
                "security": item.get("security") if isinstance(item.get("security"), list) else [],
            }
        )
    if not operations:
        raise LLMSpecError("LLM 没有解析出可用 operation。")
    return operations


def parse_with_llm(
    root: str | Path,
    *,
    content: str,
    name: str,
    env_id: str,
    business_rules: str,
    model: ModelPort | None,
) -> dict[str, Any]:
    if model is None:
        raise LLMSpecError("没有配置模型，无法用 LLM 解析文档。")
    text = content[:_MAX_CONTENT_CHARS]
    prompt = f"文档名：{name}\n环境：{env_id}\n\n文档内容：\n{text}\n\n请提取接口，只输出 JSON。"
    try:
        reply = model.complete(system=_SYSTEM, prompt=prompt, temperature=0.0)
    except ModelUnavailable as exc:
        raise LLMSpecError("模型不可用，无法解析文档。") from exc
    except ModelCallFailed as exc:
        if exc.status_code in {401, 402, 403, 429} or any(
            word in str(exc.body or "").lower()
            for word in ("quota", "insufficient", "balance", "rate limit", "额度", "余额")
        ):
            raise ModelQuotaExceededError(str(exc)) from exc
        raise LLMSpecError(f"模型调用失败：{exc}") from exc
    raw = _extract_json(reply.text)
    operations = _validate_operations(raw.get("operations"))
    summary_raw = raw.get("summary")
    summary_source: dict[str, Any] = summary_raw if isinstance(summary_raw, dict) else {}
    summary = {
        "title": str(summary_source.get("title") or name or ""),
        "version": str(summary_source.get("version") or ""),
        "description": str(summary_source.get("description") or ""),
        "base_path": "",
        "server_urls": [],
        "parser": "llm",
        "prompt_hash": hashlib.sha256(prompt.encode("utf-8")).hexdigest()[:16],
    }
    return save_parsed_spec(
        root,
        content=content,
        name=name,
        env_id=env_id,
        operations=operations,
        summary=summary,
        format="llm",
        business_rules=business_rules,
    )


__all__ = ["LLMSpecError", "parse_with_llm"]
