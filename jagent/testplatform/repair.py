"""V8 测试平台 · AI 失败解释与修复建议。

LLM 只产出分析/草案，不执行、不自动应用、不改断言。
"""

from __future__ import annotations

import uuid
from pathlib import Path
from typing import Any

from ..ports import ModelPort
from .llm_common import complete_json
from .plans import PlanError, get_plan, normalize_plan
from .runner import TestPlatformError, get_test_run
from .specs import SpecError, get_business_rules, get_operations, get_spec

_SYSTEM = """你是接口测试失败分析师。只输出严格 JSON，不要 Markdown，不要解释。
可信边界：你只能基于给定证据分析，不能假设未提供的接口行为。
分类只能取 test_data / test_assertion / api_bug / environment / unknown。
assertion.target 只能是 status / header.<name> / json.<path> / body(schema) / time_ms。
JSON 字段用 json.foo，不要用 json_path。
JSON 形状：
{"classification":"...","summary":"...","findings":[{"evidence":"...","conclusion":"...","confidence":"high|medium|low"}],"plan":null}
如果是修复建议，把 plan 填成完整 TestPlan JSON；不要在 plan 里删掉原断言来“修绿”。
"""


def _failure_evidence(test_run: dict[str, Any]) -> list[dict[str, Any]]:
    evidence: list[dict[str, Any]] = []
    for result in test_run.get("results") or []:
        if not isinstance(result, dict):
            continue
        failed = [
            item
            for item in (result.get("assertions") or [])
            if isinstance(item, dict) and item.get("status") != "passed"
        ]
        if not failed and not result.get("error") and result.get("status_verdict") == "passed":
            continue
        evidence.append(
            {
                "step_id": result.get("step_id"),
                "method": result.get("method"),
                "path": result.get("path"),
                "http_status": result.get("status"),
                "error": result.get("error"),
                "assertions": failed,
            }
        )
    return evidence


def _prompt(root: str | Path, test_run: dict[str, Any], plan: dict[str, Any], *, repair: bool) -> str:
    spec_id = str(plan.get("spec_id") or "")
    spec = get_spec(root, spec_id)
    rules = get_business_rules(root, spec_id)[:20_000]
    operations = [
        {
            "operation_id": op.get("operation_id"),
            "method": op.get("method"),
            "path": op.get("path"),
            "summary": op.get("summary"),
        }
        for op in get_operations(root, spec_id)
    ]
    evidence = _failure_evidence(test_run)
    instruction = (
        "请给出修复建议：保留业务意图和原断言；只有证据证明断言本身错时才改断言，并在 findings 里说明。"
        "返回完整 TestPlan 到 plan；不要执行。"
        if repair
        else "请解释失败，不要给 TestPlan。plan 固定为 null。"
    )
    return (
        f"Spec: {spec.get('name', '')} ({spec_id})\n"
        f"业务规则：\n{rules or '（无）'}\n\n"
        f"Operations：\n{operations}\n\n"
        f"TestPlan：\n{plan}\n\n"
        f"失败证据（TestRun）：\n{evidence}\n\n"
        f"{instruction}\n只输出 JSON。"
    )


def _assertion_changes(original: dict[str, Any], repaired: dict[str, Any]) -> list[dict[str, Any]]:
    def mapping(plan: dict[str, Any]) -> dict[tuple[str, str, str], Any]:
        rows: dict[tuple[str, str, str], Any] = {}
        for step in plan.get("steps") or []:
            if not isinstance(step, dict):
                continue
            step_id = str(step.get("id") or "")
            for assertion in step.get("assertions") or []:
                if isinstance(assertion, dict):
                    key = (step_id, str(assertion.get("target")), str(assertion.get("op")))
                    rows[key] = assertion.get("expected")
        return rows

    before = mapping(original)
    after = mapping(repaired)
    changes: list[dict[str, Any]] = []
    for key, expected in before.items():
        if key not in after:
            changes.append({"step_id": key[0], "target": key[1], "op": key[2], "change": "removed"})
        elif after[key] != expected:
            changes.append(
                {
                    "step_id": key[0],
                    "target": key[1],
                    "op": key[2],
                    "change": "expected_changed",
                    "before": expected,
                    "after": after[key],
                }
            )
    for key in after.keys() - before.keys():
        changes.append({"step_id": key[0], "target": key[1], "op": key[2], "change": "added"})
    return changes


def _analysis(
    root: str | Path,
    test_run: dict[str, Any],
    plan: dict[str, Any],
    *,
    repair: bool,
    model: ModelPort | None,
) -> dict[str, Any]:
    raw = complete_json(model, system=_SYSTEM, prompt=_prompt(root, test_run, plan, repair=repair))
    return _analysis_from_raw(raw)


def explain_run(root: str | Path, test_run_id: str, model: ModelPort | None) -> dict[str, Any]:
    test_run = get_test_run(root, test_run_id)
    plan = get_plan(root, str(test_run.get("plan_id") or ""))
    analysis = _analysis(root, test_run, plan, repair=False, model=model)
    return {"analysis": analysis, "test_run_id": test_run_id, "plan_id": plan.get("plan_id")}


def suggest_repair(root: str | Path, test_run_id: str, model: ModelPort | None) -> dict[str, Any]:
    test_run = get_test_run(root, test_run_id)
    original = get_plan(root, str(test_run.get("plan_id") or ""))
    raw = complete_json(model, system=_SYSTEM, prompt=_prompt(root, test_run, original, repair=True))
    analysis = _analysis_from_raw(raw)
    repair_raw = raw.get("plan")
    warnings: list[str] = []
    if not isinstance(repair_raw, dict):
        return {
            "analysis": analysis,
            "plan": None,
            "assertion_changes": [],
            "warnings": ["模型没有返回可用的 TestPlan 修复草案。"],
            "test_run_id": test_run_id,
        }
    try:
        repaired = normalize_plan(
            root,
            {
                **repair_raw,
                "plan_id": f"plan_{uuid.uuid4().hex[:8]}_repair",
                "name": f"{original.get('name', '')}（AI 修复草案）",
                "env_id": original.get("env_id", ""),
            },
            spec_id=str(original.get("spec_id") or ""),
        )
    except (SpecError, PlanError) as exc:
        return {
            "analysis": analysis,
            "plan": None,
            "assertion_changes": [],
            "warnings": [f"修复草案不合法：{exc}"],
            "test_run_id": test_run_id,
        }
    repaired["provenance"] = {
        "origin": "ai_repair",
        "model": "configured",
        "prompt_hash": "",
        "source_run_id": test_run_id,
        "repair_of": original.get("plan_id"),
    }
    changes = _assertion_changes(original, repaired)
    if changes:
        warnings.append("修复草案修改/删除了断言；必须人 review，不能自动应用。")
    return {
        "analysis": analysis,
        "plan": repaired,
        "assertion_changes": changes,
        "warnings": warnings,
        "test_run_id": test_run_id,
    }


def _analysis_from_raw(raw: dict[str, Any]) -> dict[str, Any]:
    classification = str(raw.get("classification") or "unknown")
    if classification not in {"test_data", "test_assertion", "api_bug", "environment", "unknown"}:
        classification = "unknown"
    findings_raw = raw.get("findings")
    findings = findings_raw if isinstance(findings_raw, list) else []
    return {
        "classification": classification,
        "summary": str(raw.get("summary") or ""),
        "findings": [
            {
                "evidence": str(item.get("evidence") or ""),
                "conclusion": str(item.get("conclusion") or ""),
                "confidence": str(item.get("confidence") or "low"),
            }
            for item in findings
            if isinstance(item, dict)
        ],
    }


__all__ = ["TestPlatformError", "explain_run", "suggest_repair"]
