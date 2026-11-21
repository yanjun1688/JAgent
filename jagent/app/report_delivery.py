"""run 收尾投递（R2 · grounded）：把终态 Result 复述成一段人话，并做确定性接地检查。

**为什么不在 Runner 里**（宪法 v2 I8）：模型调用不能出现在 run 的终态事务里。否则

- ``wall_s`` / ``max_wall_s`` 失真（模型耗时记不进账，也不受预算管）；
- 终态事件被慢模型拖住（qwen 实测一次 10–14s，超时上限 180s）；
- ``report.rendered.result.summary`` 变成不可重算的文本（纯函数渲染与事件各说各话）。

分工：Runner 只写模板事实（verified）；Session 在终态之后调本模块拿草稿，过确定性检查，
再以 ``advice.delivered{mode:"report", delivery:{...}}`` 投递。失败语义分场景（D-055）：

- **数字对账未过**（``number_ungrounded``）：草稿**照常投递**，降级 ``unverified`` +
  系统免责注（含未过账数字清单）+ 日志留痕——检查器从"行刑者"变成"贴标签的"
  （用户裁决 2026-11-21：诚实软失败；舍入规则明确不做，语法保持严格）；
- **指令句 / 结语说反成败 / 模型不可用 / 空草稿**：退模板文本（仍是 verified），
  **不阻断事实**——前两者是安全与误导边界，不是准确性问题。
"""

from __future__ import annotations

import dataclasses
from typing import Any

from ..contracts import Budget, Delivery, Regime, Result, RunVerdict, StepStatus
from ..grounding import (
    CHECK_DIRECTIVES,
    CHECK_NUMBERS,
    all_number_variants,
    body_numbers,
    check_numbers,
)
from ..harness.fold import RunState
from ..llm_text import bounded_observations, clip
from ..logsupport import event, warn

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


@dataclasses.dataclass(frozen=True)
class GroundedClaim:
    """一条对外主张：文本 + 可追溯证据 + 与代码判定的一致性（架构 §4.2 item 2）。"""

    text: str
    citations: tuple[int, ...]
    verdict_consistent: bool = True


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


#: 纯结构性套话，不指回任何事实（RVW-37：claim-free 文本不该挂证据）。
_META_PHRASES = ("总体情况如下", "不再逐条展开", "情况如下", "总结如下", "如上所述", "不再赘述")


def _has_factual_claim(text: str) -> bool:
    remainder = text
    for phrase in _META_PHRASES:
        remainder = remainder.replace(phrase, "")
    return bool(remainder.strip("，。；、： 　"))


def _claims(text: str, run: RunState, result: Result) -> tuple[GroundedClaim, ...]:
    """逐主张生成可核对结构：没有可溯源主张的文本不带 grounds（RVW-37/38）。"""

    claims: list[GroundedClaim] = []
    all_seqs = tuple(seq for state in run.step_list() for seq in (state.evidence_seqs or ()))
    for raw, variants in body_numbers(text):
        citations = (
            tuple(
                seq
                for state in run.step_list()
                for seq in (state.evidence_seqs or ())
                if variants & all_number_variants(str(state.observations))
            )
            or all_seqs
        )
        claims.append(GroundedClaim(raw, citations))
    if not claims and _has_factual_claim(text):
        claims.append(GroundedClaim("summary", all_seqs))
    if any(word in text for word in (*_SUCCESS_CLAIMS, *_FAILURE_CLAIMS)):
        claims.append(GroundedClaim("verdict", (), _verdict_consistent(text, result)))
    return tuple(claims)


def _grounds(claims: tuple[GroundedClaim, ...]) -> tuple[int, ...]:
    return tuple(dict.fromkeys(seq for claim in claims for seq in claim.citations))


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

    grounded, missing = check_numbers(text, facts)
    if not grounded:
        # 诚实软失败（D-055）：草稿照投，降级 unverified。检查器贴标签，不当行刑者——
        # 错误方向安全：真数字被标"未核验"，而不是假数字被标"已核对"（I3：unverified
        # 永远不算通过）。未过账数字清单进免责注与日志，用户可循迹到证据链/日志核对。
        listed = list(missing[:8])
        note = f"（注：以上数字未通过核对——{'、'.join(listed)} 与证据对不上；以工具原始数据为准，详情见后端日志。）"
        warn("delivery unverified", run=run.run_id, reason="number_ungrounded", numbers=listed)
        return Delivery(
            text=f"{text}\n\n{note}",
            regime=Regime.UNVERIFIED,
            checks=(CHECK_DIRECTIVES, CHECK_NUMBERS),
            grounds=(),
            fallback={"bool": False, "reason": f"number_ungrounded:{','.join(listed)}"},
        )

    claims = _claims(text, run, result)
    if any(not claim.verdict_consistent for claim in claims):
        # Sensor 真的会失败：结语结论与代码判定相反时不得进 GROUNDED（RVW-38）。
        warn("delivery downgraded", run=run.run_id, reason="verdict_inconsistent")
        return dataclasses.replace(template, fallback={"bool": True, "reason": "verdict_inconsistent"})

    grounds = _grounds(claims)
    event("delivery grounded", run=run.run_id, chars=len(text), grounds=len(grounds))
    return Delivery(
        text=text,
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
    }
