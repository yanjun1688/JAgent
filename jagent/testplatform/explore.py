"""V8 测试平台 · 探索模式（Mode C）。

LLM 基于 API 文档 + 业务规则提出候选场景；只产出 findings + draft TestPlan，
不执行、不自动保存为 approved。
"""

from __future__ import annotations

import uuid
from pathlib import Path
from typing import Any

from ..ports import ModelPort
from .llm_common import complete_json
from .plans import PlanError, normalize_plan
from .specs import SpecError, get_business_rules, get_operations, get_spec

_SYSTEM = """你是接口探索测试设计师。只输出严格 JSON，不要 Markdown，不要解释。
基于给定 API operations 和业务规则提出值得测的场景；不要发明未列出的接口。
默认只读；只有用户目标明确要求写操作时才使用写接口。
每个 step 至少一个 assertion；不要输出密码/token 值。
assertion.target 只能是 status / header.<name> / json.<path> / body(schema) / time_ms。
JSON 字段用 json.foo，不要用 json_path。
JSON 形状：
{"findings":[{"title":"...","business":"...","risk":"high|medium|low","evidence":"..."}],"plan":{"name":"...","steps":[{"id":"...","operation_id":"...","request":{"method":"GET","path":"...","query":{},"headers":{},"body":null},"extract":{},"assertions":[{"target":"status","op":"eq","expected":200}],"depends_on":[]}]}}
可用运行变量：${run_id}、${timestamp}、${unique_email}、${env_id}。
任何 ${steps.<id>.<key>} 必须由前一步 extract 提供；没有 extract 就不要写变量。
"""


def _plan_from_raw(
    root: str | Path,
    *,
    spec_id: str,
    env_id: str,
    intent: str,
    plan_raw: dict[str, Any],
) -> dict[str, Any]:
    return normalize_plan(
        root,
        {
            **plan_raw,
            "plan_id": f"plan_{uuid.uuid4().hex[:8]}_explore",
            "name": f"{intent.strip() or 'AI 探索'}（探索草案）",
            "env_id": env_id,
        },
        spec_id=spec_id,
    )


def explore(
    root: str | Path,
    *,
    spec_id: str,
    intent: str,
    model: ModelPort | None,
) -> dict[str, Any]:
    spec = get_spec(root, spec_id)
    operations = [
        {
            "operation_id": op.get("operation_id"),
            "method": op.get("method"),
            "path": op.get("path"),
            "summary": op.get("summary"),
            "security": op.get("security") or [],
        }
        for op in get_operations(root, spec_id)
    ]
    rules = get_business_rules(root, spec_id)[:20_000]
    prompt = (
        f"环境：{spec.get('env_id', '')}\n"
        f"探索目标：{intent.strip() or '从业务规则中寻找值得补测的场景'}\n\n"
        f"业务规则：\n{rules or '（无）'}\n\n"
        f"可用 operations：\n{operations}\n\n"
        "请给出 findings 和候选 TestPlan。只输出 JSON。"
    )
    raw = complete_json(model, system=_SYSTEM, prompt=prompt)
    findings_raw = raw.get("findings")
    findings_source = findings_raw if isinstance(findings_raw, list) else []
    findings = [
        {
            "title": str(item.get("title") or ""),
            "business": str(item.get("business") or ""),
            "risk": str(item.get("risk") or "medium"),
            "evidence": str(item.get("evidence") or ""),
        }
        for item in findings_source
        if isinstance(item, dict)
    ]
    warnings: list[str] = []
    plan_raw = raw.get("plan")
    if not isinstance(plan_raw, dict):
        return {"findings": findings, "plan": None, "warnings": ["模型没有返回候选 TestPlan。"]}
    try:
        plan = _plan_from_raw(
            root,
            spec_id=spec_id,
            env_id=str(spec.get("env_id", "")),
            intent=intent,
            plan_raw=plan_raw,
        )
    except (SpecError, PlanError) as first:
        warnings.append(f"探索草案首次校验失败，已请求 AI 自修正：{first}")
        retry_prompt = (
            f"{prompt}\n\n上一次计划未通过校验：{first}\n"
            f"上一次计划：{plan_raw}\n"
            "请只输出修正后的完整 JSON；确保每个变量都来自前一步 extract。"
        )
        retry_raw = complete_json(model, system=_SYSTEM, prompt=retry_prompt)
        retry_plan = retry_raw.get("plan")
        if not isinstance(retry_plan, dict):
            return {"findings": findings, "plan": None, "warnings": warnings}
        try:
            plan = _plan_from_raw(
                root,
                spec_id=spec_id,
                env_id=str(spec.get("env_id", "")),
                intent=intent,
                plan_raw=retry_plan,
            )
        except (SpecError, PlanError) as second:
            warnings.append(f"AI 自修正后仍不合法：{second}")
            return {"findings": findings, "plan": None, "warnings": warnings}
    plan["provenance"] = {
        "origin": "ai_explore",
        "model": "configured",
        "prompt_hash": "",
        "source_run_id": None,
    }
    if any(
        str(step.get("request", {}).get("method", "")).upper() in {"POST", "PUT", "PATCH", "DELETE"}
        for step in plan["steps"]
    ):
        warnings.append("候选计划包含写请求；保存后仍需批准，运行前还需写审批。")
    return {"findings": findings, "plan": plan, "warnings": warnings}


__all__ = ["explore"]
