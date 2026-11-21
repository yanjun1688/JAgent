"""run 收尾投递（R2 · grounded）：把终态 Result 复述成一段人话，并做确定性接地检查。

**为什么不在 Runner 里**（宪法 v2 I8）：模型调用不能出现在 run 的终态事务里。否则

- ``wall_s`` / ``max_wall_s`` 失真（模型耗时记不进账，也不受预算管）；
- 终态事件被慢模型拖住（qwen 实测一次 10–14s，超时上限 180s）；
- ``report.rendered.result.summary`` 变成不可重算的文本（纯函数渲染与事件各说各话）。

分工：Runner 只写模板事实（verified）；Session 在终态之后调本模块拿草稿，过确定性检查，
再以 ``advice.delivered{mode:"report", delivery:{...}}`` 投递。失败语义（D-055/D-057）：

- **数字**：唯一合法通道是槽位渲染（:mod:`jagent.slot_render`，代码从观测填数，
  舍入由代码做）；手写数字一律降档 ``unverified`` 照投 + 免责注——对账语法退役，
  "数字已核对"只能由槽位构造达成；
- **指令句**：硬拦退模板（安全边界，不是准确性问题）；
- **结语说反成败**：降档 unverified（梯度统一：准确性问题只贴标签）；
- **模型不可用 / 空草稿**：退模板（没有草稿可标注）。
"""

from __future__ import annotations

import dataclasses
from typing import Any

from ..contracts import Budget, Delivery, Regime, Result, RunVerdict, StepStatus
from ..grounding import CHECK_DIRECTIVES, CHECK_NUMBERS, number_claims
from ..harness.fold import RunState
from ..llm_text import bounded_observations, clip
from ..logsupport import event, warn
from ..slot_render import render_slots

#: 事实包里最多带几步的兜底（未注入 Budget 时）：预算里是 ``delivery_max_steps``。
SUMMARY_MAX_STEPS = 12
#: 事实包里单条文字（失败原因 / note / 模板摘要）的上限。
SUMMARY_TEXT_CHARS = 600


def summary_facts(run: RunState, result: Result, *, budget: Budget | None = None) -> dict[str, Any]:
    """收尾复述的事实包：只装受信组件已有的事实，不装推断。

    - ``verdict`` / ``remaining_plan`` / ``budget_used`` 来自 ``Result``（代码判定）；
    - 每步的 status / attempts / failure_class / error_code / verified_reason 来自事件投影；
    - ``observations`` 走 ``bounded_observations``，但用 **投递侧预算**（``delivery_*``）：
      这是"报结果"的上下文，不能沿用修复 prompt 的小预算（8 字段 × 120 字符）——
      实测会把行情价格剪掉，模型只能说"内容被截断"（D-046）；
    - ``template_summary`` 是 Reporter 的模板摘要：失败时那里的"转人工"说明不能被吞掉。
    """

    max_steps = int(getattr(budget, "delivery_max_steps", SUMMARY_MAX_STEPS) or SUMMARY_MAX_STEPS)
    value_chars = int(getattr(budget, "delivery_observation_chars", 2000) or 2000)
    total_chars = int(getattr(budget, "delivery_observations_chars", 8000) or 8000)
    plan_steps = run.plan.by_id() if run.plan is not None else {}
    states = run.step_list()
    steps: list[dict[str, Any]] = []
    for state in states:
        step = plan_steps.get(state.id)
        steps.append(
            {
                "id": state.id,
                "tool": getattr(step, "tool", "") or "",
                "status": state.status,
                "attempts": state.attempts,
                "failure_class": state.failure_class or "",
                "error_code": state.error_code or "",
                "reason": clip(state.verified_reason or "", SUMMARY_TEXT_CHARS),
                "observations": bounded_observations(
                    state.observations,
                    fields=16,
                    value_chars=value_chars,
                    total_chars=total_chars,
                ),
            }
        )
    passed = sum(1 for state in states if state.status == StepStatus.PASSED)
    return {
        "run_id": run.run_id,
        "verdict": result.verdict.value,
        "kind": run.kind,
        "steps_total": len(states),
        "steps_passed": passed,
        "steps": steps[:max_steps],
        "steps_omitted": max(0, len(steps) - max_steps),
        "fail_reason": clip(run.fail_reason or "", SUMMARY_TEXT_CHARS),
        "template_summary": clip(result.summary, SUMMARY_TEXT_CHARS * 2),
        "remaining_plan": list(result.remaining_plan),
        "budget_used": dict(result.budget_used),
    }


def _directive_codes(text: str) -> tuple[str, ...]:
    """言语行为检查（I4）：只取"指令性表述"，不取数字规则——数字走接地对账。

    惰性 import：``gate/`` 依赖 ``contracts``，不能反向依赖 ``app/``。
    """

    from ..gate.rules import scan_reply

    return tuple(
        getattr(violation, "code", "")
        for violation in scan_reply(text)
        if getattr(violation, "code", "") == "REPLY_DIRECTIVE"
    )


#: 结语里对成败的断言（用于与 Result.verdict 做代码级对账，不依赖模型自觉遵守）。
_SUCCESS_CLAIMS = ("成功完成", "全部成功", "顺利完成", "全部完成", "非常理想", "已完成", "顺利结束")
_FAILURE_CLAIMS = ("失败", "未完成", "没能完成", "未能完成", "出错了")


def _verdict_consistent(text: str, result: Result) -> bool:
    positive = any(word in text for word in _SUCCESS_CLAIMS)
    negative = any(word in text for word in _FAILURE_CLAIMS)
    return not (
        (result.verdict is RunVerdict.COMPLETED and negative and not positive)
        or (result.verdict in (RunVerdict.FAILED, RunVerdict.CANCELLED) and positive and not negative)
    )


def build_run_delivery(
    run: RunState, result: Result, *, summarizer: Any = None, budget: Budget | None = None
) -> Delivery:
    """终态 Result → 对外文本。没有总结器/草稿不合格时返回模板文本（verified）。"""

    template = Delivery(
        text=result.summary,
        regime=Regime.VERIFIED,
        fallback={"bool": False, "reason": ""},
    )
    if summarizer is None:
        return template

    facts = summary_facts(run, result, budget=budget)
    try:
        draft = summarizer.summarize(facts)
    except Exception as exc:  # noqa: BLE001 - 复述失败不能拖垮终态
        warn(
            "delivery downgraded",
            run=run.run_id,
            reason="model_unavailable",
            error=f"{type(exc).__name__}: {exc}",
        )
        return dataclasses.replace(template, fallback={"bool": True, "reason": "model_unavailable"})

    text = draft.strip() if isinstance(draft, str) else ""
    if not text:
        warn("delivery downgraded", run=run.run_id, reason="draft_empty")
        return dataclasses.replace(template, fallback={"bool": True, "reason": "draft_empty"})

    codes = _directive_codes(text)
    if codes:
        warn("delivery downgraded", run=run.run_id, reason="directive", codes=list(codes))
        return dataclasses.replace(template, fallback={"bool": True, "reason": "directive"})

    # 槽位渲染（D-057）：数字的唯一合法通道——代码从观测填数，舍入由代码做。
    resolver = {state.id: dict(state.observations or {}) for state in run.step_list()}
    raw_cap = int(getattr(budget, "delivery_observation_chars", 2000) or 2000)
    rendered, slots = render_slots(text, resolver, raw_max_chars=raw_cap)
    # 手写数字声明（预渲染原文）：一律降档 unverified，不判对错——
    # 对账语法退役（D-057），"数字已核对"只能由槽位构造达成。
    prose = number_claims(text)
    consistent = _verdict_consistent(rendered, result)

    soft: list[str] = []
    if prose:
        soft.append("prose_numbers:" + ",".join(prose[:8]))
    if slots.unresolved:
        soft.append("slots_unresolved:" + ",".join(slots.unresolved[:8]))
    if not consistent:
        soft.append("verdict_inconsistent")

    seqs_by_step = {state.id: tuple(state.evidence_seqs or ()) for state in run.step_list()}
    grounds = tuple(dict.fromkeys(seq for step, _field in slots.resolved for seq in seqs_by_step.get(step, ())))

    if soft:
        # 诚实软失败（D-055/D-057）：草稿照投 + 降档 unverified + 免责注列清单。
        # 梯度统一：准确性问题只贴标签，不没收内容；槽位溯源（grounds）仍如实保留。
        detail_bits: list[str] = []
        if prose:
            detail_bits.append("手写数字未核对：" + "、".join(prose[:8]))
        if slots.unresolved:
            detail_bits.append("槽位缺数据：" + "、".join(slots.unresolved[:8]))
        if not consistent:
            detail_bits.append("结语与运行判定不一致")
        note = f"（注：以下内容未经核对——{'；'.join(detail_bits)}。以工具原始数据为准，详情见后端日志。）"
        warn("delivery unverified", run=run.run_id, reason=";".join(soft))
        return Delivery(
            text=f"{rendered}\n\n{note}",
            regime=Regime.UNVERIFIED,
            checks=(CHECK_DIRECTIVES,),
            grounds=grounds,
            fallback={"bool": False, "reason": ";".join(soft)},
        )

    event(
        "delivery grounded",
        run=run.run_id,
        chars=len(rendered),
        grounds=len(grounds),
        slots=len(slots.resolved),
    )
    return Delivery(
        text=rendered,
        regime=Regime.GROUNDED,
        checks=(CHECK_DIRECTIVES, CHECK_NUMBERS),
        grounds=grounds,
        fallback={"bool": False, "reason": ""},
    )


def delivery_dict(delivery: Delivery | None) -> dict[str, Any] | None:
    """`Delivery` → 事件/API 载荷（regime 必填，checks/grounds 有序）。"""

    if delivery is None:
        return None
    return {
        "regime": delivery.regime.value,
        "checks": list(delivery.checks),
        "grounds": list(delivery.grounds),
        "fallback": dict(delivery.fallback),
        "artifact_id": delivery.artifact_id,
        "blocks": [
            {
                "kind": block.kind,
                "regime": block.regime.value,
                "text": block.text,
                "claims": [
                    {
                        "kind": claim.kind,
                        "ref": claim.ref,
                        **({"value": claim.value} if claim.value else {}),
                        **({"seq": claim.seq} if claim.seq is not None else {}),
                        **({"sha256": claim.sha256} if claim.sha256 else {}),
                    }
                    for claim in block.claims
                ],
            }
            for block in delivery.blocks
        ],
        "claims": [
            {
                "kind": claim.kind,
                "ref": claim.ref,
                **({"value": claim.value} if claim.value else {}),
                **({"seq": claim.seq} if claim.seq is not None else {}),
                **({"sha256": claim.sha256} if claim.sha256 else {}),
            }
            for claim in delivery.claims
        ],
    }
