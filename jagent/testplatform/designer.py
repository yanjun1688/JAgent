"""V8 测试平台 · LLM 测试设计。

原则：LLM 只产出 TestPlan draft，不执行 HTTP、不判定 pass/fail。
模型不可用或输出不合法时，退回确定性的只读模板草案。
"""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Any

from ..agent.model import ModelCallFailed
from ..ports import ModelPort, ModelUnavailable
from .plans import PlanError, fallback_design, normalize_plan
from .specs import get_business_rules, get_operations, get_spec

_MAX_OPERATIONS_FOR_PROMPT = 80
_MAX_RULES_CHARS = 20_000
_QUOTA_STATUS = {401, 402, 403, 429}
_QUOTA_WORDS = ("quota", "insufficient", "balance", "rate limit", "too many requests", "额度", "余额", "token")


class ModelQuotaExceededError(RuntimeError):
    """模型额度/鉴权耗尽：停止真实 LLM 评估，不退回模板继续跑。"""

    code = "model_quota_exhausted"


_SYSTEM = """你是接口测试设计器。只输出严格 JSON，不要 Markdown，不要解释。
规则：
- 只能使用给定 operations 里的 operation_id、method、path。
- 不要发明接口、字段、认证方式或业务规则。
- 每个 step 至少一个 assertion。
- assertion target 只能是 status / header.<name> / json.<path> / body(schema) / time_ms。
- 写请求只能来自给定 operations，且不要假设已批准。
- 不要输出密码/token 值；需要 token 时用 ${steps.<step_id>.<key>} 引用。
- 可用运行变量：${run_id}、${timestamp}、${unique_email}、${env_id}。
- 如果业务规则不足以设计，输出空 steps，不要编造。
JSON 形状：
{"name":"...","steps":[{"id":"...","operation_id":"...","request":{"method":"GET","path":"...","query":{},"headers":{},"body":null},"extract":{},"assertions":[{"target":"status","op":"eq","expected":200}],"depends_on":[]}],"tags":[]}
"""


def _compact_operation(operation: dict[str, Any]) -> dict[str, Any]:
    return {
        "operation_id": operation.get("operation_id"),
        "method": operation.get("method"),
        "path": operation.get("path"),
        "summary": operation.get("summary"),
        "parameters": operation.get("parameters") or [],
        "request_schema": operation.get("request_schema"),
        "responses": operation.get("responses") or {},
        "security": operation.get("security") or [],
    }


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
            raise PlanError("模型没有返回 JSON 对象。") from None
        data = json.loads(stripped[start : end + 1])
    if not isinstance(data, dict):
        raise PlanError("模型返回的 JSON 顶层不是对象。")
    return data


def _is_quota_failure(exc: ModelCallFailed) -> bool:
    if exc.status_code in _QUOTA_STATUS:
        return True
    body = str(exc.body or "").lower()
    return any(word in body for word in _QUOTA_WORDS)


def design_plan(
    root: str | Path,
    *,
    spec_id: str,
    intent: str,
    model: ModelPort | None,
) -> dict[str, Any]:
    spec = get_spec(root, spec_id)
    operations = get_operations(root, spec_id)[:_MAX_OPERATIONS_FOR_PROMPT]
    business_rules = get_business_rules(root, spec_id)[:_MAX_RULES_CHARS]
    warnings: list[str] = []
    if not operations:
        raise PlanError("Spec 没有 operations，无法设计测试。")
    prompt = (
        f"环境：{spec.get('env_id', '')}\n"
        f"用户目标：{intent.strip() or '对接口做自动化测试'}\n\n"
        f"业务规则/说明：\n{business_rules or '（无额外业务规则）'}\n\n"
        f"可用 operations：\n{json.dumps([_compact_operation(op) for op in operations], ensure_ascii=False)}\n\n"
        "请设计一个可执行的 TestPlan。只输出 JSON。"
    )
    plan: dict[str, Any] | None = None
    if model is not None:
        try:
            reply = model.complete(system=_SYSTEM, prompt=prompt, temperature=0.0)
            raw = _extract_json(reply.text)
            plan = normalize_plan(
                root,
                {**raw, "env_id": raw.get("env_id") or spec.get("env_id", ""), "name": raw.get("name") or intent},
                spec_id=spec_id,
            )
            plan["provenance"] = {
                "origin": "ai_design",
                "model": "configured",
                "prompt_hash": hashlib.sha256(prompt.encode("utf-8")).hexdigest()[:16],
                "source_run_id": None,
            }
        except ModelCallFailed as exc:
            if _is_quota_failure(exc):
                raise ModelQuotaExceededError(str(exc)) from exc
            warnings.append(f"模型调用失败，已退回模板：{exc}")
            plan = None
        except (ModelUnavailable, PlanError, ValueError, TypeError) as exc:
            warnings.append(f"模型草案不可用，已退回模板：{type(exc).__name__}: {exc}")
            plan = None
    else:
        warnings.append("未配置模型，已使用模板草案。")
    if plan is None:
        plan = fallback_design(root, spec_id=spec_id, intent=intent, business_rules=business_rules)
        plan["provenance"] = {
            "origin": "template",
            "model": "",
            "prompt_hash": "",
            "source_run_id": None,
        }
    return {"plan": plan, "warnings": warnings, "operation_count": len(operations)}


__all__ = ["design_plan"]
