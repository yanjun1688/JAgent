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
from .types import FrozenPlan, Reason, Summary

SUMMARY_SCOPES = frozenset({"request", "epoch_delta"})

_SYSTEM = """你是一个执行结果的收口器。结合用户目标与围栏里给出的执行事实，直接回应用户关心的结果。

规则：
1. 只能陈述围栏里给出的事实，不得新增数字、命令、结论。
2. 至少一条理由必须引用已通过的步骤：ref 形如 "step:<key>"，kind 用 "sourced"。
3. 其余理由如果只是你的推断，kind 用 "inferred"，不要填 ref。
4. 失败时如实说明失败在哪，不得声称已修好。

只输出 JSON：
{"conclusion":"...","reasons":[{"text":"...","kind":"sourced","ref":"step:t1"}]}
"""

_EPOCH_DELTA_SYSTEM = """你是一个多 Epoch Job 中单个 Epoch 的执行结果收口器。

本轮执行范围：
1. 只报告本轮围栏事实中实际发生的事，不得对未在本轮事实中出现的文件、阶段或动作断言“不存在”或“未完成”。
2. 全局进度由累计已验证动作维护。不要把本轮的缺席当成全局缺席。
3. 至少一条理由引用本轮已通过步骤：ref 形如 "step:<key>"，kind 用 "sourced"。
4. 只能陈述围栏事实，不得新增数字、命令、结论；失败时如实说明本轮失败。

只输出 JSON：
{"conclusion":"...","reasons":[{"text":"...","kind":"sourced","ref":"step:t1"}]}
"""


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


def _clip_observations(raw: Mapping[str, Any], limit: int = 1200) -> dict[str, Any]:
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
    failure: str = "",
    max_chars: int = 16000,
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
    parts.extend([fence.open, *fence.data_lines(body), fence.close])
    prompt = "\n".join(parts)
    try:
        system = _EPOCH_DELTA_SYSTEM if scope == "epoch_delta" else _SYSTEM
        reply = model.complete(system=system, prompt=prompt, temperature=0.0)
        if on_reply is not None:
            on_reply(reply)
    except (ModelUnavailable, ModelCallFailed):
        # 模型不可用 / 配额耗尽：退回模板收口，不让整条链路失败。
        return template_summary(plan, results, failure=failure, scope=scope)
    summary = _parse(str(getattr(reply, "text", "") or ""), plan, results, failure=failure, scope=scope)
    return summary if summary is not None else template_summary(plan, results, failure=failure, scope=scope)


def _parse(
    raw: str,
    plan: FrozenPlan,
    results: Mapping[str, StepOutcome],
    *,
    failure: str,
    scope: str = "request",
) -> Summary | None:
    _check_scope(scope)
    data = parse_json_object(raw or "", prefer_keys=("conclusion", "reasons"))
    if data is None:
        return None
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

    sourced = sum(1 for r in reasons if r.kind == "sourced")
    if sourced == 0:
        # 模型没给出可采信的证据 → 不装作有，退回模板（模板构造上满足 I9）。
        return None
    return Summary(conclusion=clip(conclusion, 800), reasons=tuple(reasons[:8]), generated_by="llm", scope=scope)
