"""run 收尾投递（thin-delivery wave）：事实块 + 模型解读，两半分开。

**为什么不在 Runner 里**（宪法 v2 I8）：模型调用不能出现在 run 的终态事务里。否则

- ``wall_s`` / ``max_wall_s`` 失真（模型耗时记不进账，也不受预算管）；
- 终态事件被慢模型拖住（qwen 实测一次 10–14s，超时上限 180s）；
- ``report.rendered.result.summary`` 变成不可重算的文本（纯函数渲染与事件各说各话）。

本 wave 的分工（取代 D-058 的分格模型）：

- **事实块**：``facts_block.render_facts`` 从 fold 投影排版，代码写、模型碰不到；
- **解读**：模型看着事实包写的一段话；不参与判定、不做逐字对账、不下档；
- **清理**：解读里若仍出现 ``[[...]]``（我们自己的语法），删掉那段——这不是
  "检查它说得对不对"，是清理我们自己的标记。

模型不可用 / 空草稿 / 指令句：只给事实块 + ``fallback{reason}``，事实永不缺席。
"""

from __future__ import annotations

from typing import Any

from ..contracts import Budget, Claim, Delivery, Result, StepStatus
from ..harness.fold import RunState
from ..llm_text import bounded_observations, clip
from ..logsupport import event, warn
from .facts_block import render_facts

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
    """言语行为检查（I4）：只取"指令性表述"，不取数字规则——数字走槽位构造。

    惰性 import：``gate/`` 依赖 ``contracts``，不能反向依赖 ``app/``。
    """

    from ..gate.rules import scan_reply

    return tuple(
        getattr(violation, "code", "")
        for violation in scan_reply(text)
        if getattr(violation, "code", "") == "REPLY_DIRECTIVE"
    )


def _scrub_slot_syntax(text: str) -> str:
    """删掉解读里残留的 ``[[...]]``（平衡方括号，支持 ``[0]`` 下标）。

    这是**我们自己的语法**，不该出现在用户可见文本里。所以这里不是"检查模型
    说得对不对"，而是清掉我们自己的标记：命中即整段删除，不替换成"数据缺失"
    （新契约里没有槽位语义，留一个占位符反而是新噪音）。没有配对的 ``[[``
    一路删到结尾——宁可少一句，也不把语法漏给用户。
    """

    out: list[str] = []
    index = 0
    while index < len(text):
        if not text.startswith("[[", index):
            out.append(text[index])
            index += 1
            continue
        depth = 0
        cursor = index
        while cursor < len(text):
            if text.startswith("[[", cursor):
                depth += 1
                cursor += 2
                continue
            if text.startswith("]]", cursor):
                depth -= 1
                cursor += 2
                if depth == 0:
                    break
                continue
            cursor += 1
        if depth != 0:
            break  # 没配对：从 `[[` 起全部丢弃（不把语法漏出去）
        index = cursor
    return "".join(out)


def build_run_delivery(
    run: RunState,
    result: Result,
    *,
    summarizer: Any = None,
    budget: Budget | None = None,
    artifacts: dict[str, list[tuple[str, str]]] | None = None,
) -> Delivery:
    """终态 Result → 交付（thin-delivery wave S3）。

    一次回答只有两半：**事实块**（代码写）与**解读**（模型写）。

    - 事实来自 fold 投影，模型看不到也改不了；模型挂掉事实照常产出；
    - 解读只做一次 `[[...]]` 清洗（那是**我们自己的语法**，不该漏给用户），
      不做数字对账、不下档——它不参与任何判定；
    - 模型不可用 / 空草稿 / 指令句：只给事实块 + `fallback{reason}`。
    """

    del artifacts  # 制品并入事实块排在 S4（本片先只交付执行事实）

    #: 事实块由代码写：输入是 fold 投影，模型碰不到（thin-delivery wave S2）。
    facts_text = render_facts(
        run,
        result,
        max_steps=int(getattr(budget, "delivery_max_steps", SUMMARY_MAX_STEPS) or SUMMARY_MAX_STEPS),
        value_chars=int(getattr(budget, "delivery_observation_chars", 2000) or 2000),
    )

    if summarizer is None:
        return Delivery(text=facts_text, facts=facts_text)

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
        return Delivery(text=facts_text, facts=facts_text, fallback={"bool": True, "reason": "model_unavailable"})

    text = draft.strip() if isinstance(draft, str) else ""
    if not text:
        warn("delivery downgraded", run=run.run_id, reason="draft_empty")
        return Delivery(text=facts_text, facts=facts_text, fallback={"bool": True, "reason": "draft_empty"})

    codes = _directive_codes(text)
    if codes:
        warn("delivery downgraded", run=run.run_id, reason="directive", codes=list(codes))
        return Delivery(text=facts_text, facts=facts_text, fallback={"bool": True, "reason": "directive"})

    interpretation = _scrub_slot_syntax(text)
    event(
        "delivery composed",
        run=run.run_id,
        facts_chars=len(facts_text),
        interpretation_chars=len(interpretation),
    )
    return Delivery(
        text=facts_text + (f"\n\n{interpretation}" if interpretation else ""),
        facts=facts_text,
        interpretation=interpretation,
    )


def delivery_dict(delivery: Delivery | None) -> dict[str, Any] | None:
    """`Delivery` → 事件/API 载荷（regime 必填，checks/grounds 有序）。"""

    if delivery is None:
        return None

    def _claim_dict(claim: Claim) -> dict[str, Any]:
        return {
            "kind": claim.kind,
            "ref": claim.ref,
            **({"value": claim.value} if claim.value else {}),
            **({"seq": claim.seq} if claim.seq is not None else {}),
            **({"sha256": claim.sha256} if claim.sha256 else {}),
        }

    return {
        "regime": delivery.regime.value,
        "checks": list(delivery.checks),
        "grounds": list(delivery.grounds),
        "fallback": dict(delivery.fallback),
        "artifact_id": delivery.artifact_id,
        "facts": delivery.facts,
        "interpretation": delivery.interpretation,
        "blocks": [
            {
                "kind": block.kind,
                "regime": block.regime.value,
                "text": block.text,
                "claims": [_claim_dict(claim) for claim in block.claims],
            }
            for block in delivery.blocks
        ],
        "claims": [_claim_dict(claim) for claim in delivery.claims],
    }
