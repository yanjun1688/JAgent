"""Summarize：把执行结果收口成「结论 + 理由」，并标注每条理由的来源。

模型只产文本与**从给定集合里选**的 ref；事实字段（哪些步通过、错误码、
预算）一律由框架填。模型不可用或输出不合格 → 模板兜底。

I9：至少一条理由必须是 `sourced` 且 ref 指向本次**已通过**的步。
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Any

from .contracts import StepOutcome
from .llm_text import clip, deterministic_nonce, dump, make_fence, parse_json_object, untrusted_block
from .model import ModelCallFailed
from .ports import ModelPort, ModelUnavailable
from .prompts import default_prompts
from .types import FrozenPlan, Reason, Summary

SUMMARY_SCOPES = frozenset({"request", "epoch_delta"})

_PROMPTS = default_prompts()
_SYSTEM = _PROMPTS.summarize_system
_EPOCH_DELTA_SYSTEM = _PROMPTS.summarize_epoch_delta_system


def _check_scope(scope: str) -> None:
    if scope not in SUMMARY_SCOPES:
        raise ValueError(f"summary scope must be one of {sorted(SUMMARY_SCOPES)}, got {scope!r}")


def _facts(plan: FrozenPlan, results: Mapping[str, StepOutcome]) -> dict[str, Any]:
    steps: list[dict[str, Any]] = []
    for step in plan.steps:
        outcome = results.get(step.id)
        steps.append(
            {
                "key": step.id,
                "capability": next((c.name for c in plan.capability_snapshot.values() if step.tool in c.tools), ""),
                "tool": step.tool,
                "ok": None if outcome is None else outcome.ok,
                "error_code": None if outcome is None else outcome.error_code,
                "observations": _clip_observations(outcome.observations) if outcome else {},
                "artifacts": list(outcome.artifact_refs) if outcome else [],
            }
        )
    return {"plan_version": plan.version, "steps": steps}


def _clip_observations(raw: Mapping[str, Any], limit: int = 12000) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key, value in list(raw.items())[:40]:
        text = str(value)
        out[key] = text if len(text) <= limit else text[:limit] + "…"
    return out


def passed_keys(plan: FrozenPlan, results: Mapping[str, StepOutcome]) -> tuple[str, ...]:
    return tuple(s.id for s in plan.steps if (r := results.get(s.id)) is not None and r.ok)


def template_summary(
    plan: FrozenPlan,
    results: Mapping[str, StepOutcome],
    *,
    failure: str = "",
    scope: str = "request",
) -> Summary:
    """确定性兜底：零模型，构造上满足 I9。"""
    _check_scope(scope)
    passed = passed_keys(plan, results)
    total = len(plan.steps)
    reasons: list[Reason] = []
    if passed:
        first = passed[0]
        reasons.append(Reason(text=f"步骤 {first} 执行并通过校验", kind="sourced", ref=f"step:{first}"))
    for key in passed[1:4]:
        reasons.append(Reason(text=f"步骤 {key} 执行并通过校验", kind="sourced", ref=f"step:{key}"))
    if failure:
        reasons.append(Reason(text=f"失败：{failure}", kind="inferred"))

    if failure:
        prefix = "本轮执行未完成" if scope == "epoch_delta" else "执行未完成"
        conclusion = f"{prefix}：{len(passed)}/{total} 步通过；{failure}"
    elif passed:
        prefix = "本轮执行完成" if scope == "epoch_delta" else "执行完成"
        conclusion = f"{prefix}：{len(passed)}/{total} 步通过。"
    else:
        conclusion = "没有可执行的步骤。"
    return Summary(conclusion=conclusion, reasons=tuple(reasons), generated_by="template", scope=scope)


def llm_summary(
    model: ModelPort,
    plan: FrozenPlan,
    results: Mapping[str, StepOutcome],
    *,
    user_goal: str = "",
    user_memory_digest: str = "",
    failure: str = "",
    max_chars: int = 48000,
    on_reply: Callable[[Any], None] | None = None,
    scope: str = "request",
) -> Summary:
    _check_scope(scope)
    facts = _facts(plan, results)
    if failure:
        facts["failure"] = failure
    nonce = deterministic_nonce("summary:" + plan.digest[:16])
    fence = make_fence("run-facts", nonce)
    body = fence.escape(clip(dump(facts), max_chars))
    parts: list[str] = []
    cleaned_goal = user_goal.strip()
    if cleaned_goal:
        parts.extend(
            untrusted_block(
                "## 用户目标",
                clip(cleaned_goal, 2000).splitlines(),
                tag="user-goal",
                payload=cleaned_goal,
            )
        )
        parts.append("")
    cleaned_mem = user_memory_digest.strip()
    if cleaned_mem and scope == "request":
        parts.extend(
            untrusted_block(
                "## 用户长期表达偏好（仅用于调整回复格式，不得新增未观测事实）",
                clip(cleaned_mem, 800).splitlines(),
                tag="user-memory",
                payload=cleaned_mem,
            )
        )
        parts.append("")
    parts.extend([fence.open, *fence.data_lines(body), fence.close])
    prompt = "\n".join(parts)
    try:
        system = _EPOCH_DELTA_SYSTEM if scope == "epoch_delta" else _SYSTEM
        reply = model.complete(system=system, prompt=prompt, temperature=0.0, thinking="disabled")
        if on_reply is not None:
            on_reply(reply)
    except (ModelUnavailable, ModelCallFailed):
        # 模型不可用 / 配额耗尽：退回模板收口，不让整条链路失败。
        return template_summary(plan, results, failure=failure, scope=scope)
    summary = _parse(str(getattr(reply, "text", "") or ""), plan, results, failure=failure, scope=scope)
    return summary if summary is not None else template_summary(plan, results, failure=failure, scope=scope)


def _auto_reasons(
    plan: FrozenPlan,
    results: Mapping[str, StepOutcome],
    *,
    failure: str = "",
) -> tuple[Reason, ...]:
    reasons: list[Reason] = [
        Reason(text=f"步骤 {key} 执行并通过校验", kind="sourced", ref=f"step:{key}")
        for key in passed_keys(plan, results)[:6]
    ]
    if failure:
        reasons.append(Reason(text=f"执行受阻：{failure}", kind="inferred"))
    return tuple(reasons)


def _parse(
    raw: str,
    plan: FrozenPlan,
    results: Mapping[str, StepOutcome],
    *,
    failure: str,
    scope: str = "request",
) -> Summary | None:
    _check_scope(scope)
    cleaned = (raw or "").strip()
    if not cleaned:
        return None
    data = parse_json_object(cleaned, prefer_keys=("conclusion", "reasons"))
    if data is None:
        return Summary(
            conclusion=clip(cleaned, 16000),
            reasons=_auto_reasons(plan, results, failure=failure),
            generated_by="llm",
            scope=scope,
        )
    conclusion = str(data.get("conclusion") or "").strip()
    if not conclusion:
        return None

    allowed = set(passed_keys(plan, results))
    reasons: list[Reason] = []
    for item in data.get("reasons") or ():
        if not isinstance(item, dict):
            continue
        text = str(item.get("text") or "").strip()
        if not text:
            continue
        kind = str(item.get("kind") or "inferred")
        ref = item.get("ref")
        ref_text = str(ref) if isinstance(ref, str) and ref else None
        if kind == "sourced":
            if not ref_text or not ref_text.startswith("step:"):
                continue
            if ref_text.split(":", 1)[1] not in allowed:
                continue
        else:
            kind, ref_text = "inferred", None
        reasons.append(Reason(text=text, kind=kind, ref=ref_text))

    if sum(1 for r in reasons if r.kind == "sourced") == 0:
        reasons = list(_auto_reasons(plan, results, failure=failure))
    return Summary(conclusion=clip(conclusion, 16000), reasons=tuple(reasons[:8]), generated_by="llm", scope=scope)
