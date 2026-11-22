"""run 收尾投递（R2 · 交付组合器）：分格子，信任档位由"谁写的"构造决定（D-058）。

**为什么不在 Runner 里**（宪法 v2 I8）：模型调用不能出现在 run 的终态事务里。否则

- ``wall_s`` / ``max_wall_s`` 失真（模型耗时记不进账，也不受预算管）；
- 终态事件被慢模型拖住（qwen 实测一次 10–14s，超时上限 180s）；
- ``report.rendered.result.summary`` 变成不可重算的文本（纯函数渲染与事件各说各话）。

分格（D-058，信任档位由"谁写的"构造决定）：

- **格子·交付本体**（系统·verified+hash）：制品槽位 ``[[步.artifact:N]]`` 逐字
  摘录 + 全文 sha256 引用（所引必逐字，可回查档案）；
- **格子·判定**（系统·verified）：Result 模板 = verdict + 步数 + 失败原因，代码写；
  可被模型以 ``[[run.verdict]]`` / ``[[run.steps_passed]]`` / ``[[run.steps_total]]``
  槽位引用——判定是账本枚举事实，系统渲染，模型不复述；
- **格子·解读**（模型·grounded/unverified）：模型只写解读；数字用槽位（代码填数），
  手写数字一律降档 unverified 照投 + 免责注（对账语法已随 D-057 退役）；
- **格子·声明**（系统·verified）：软因素清单，仅降档时出现。

成败词表检查器（``_verdict_consistent``）与"不得改写判定"/"失败不谎报修好"Guide
**成对退役**（D-058：词表在开放集上既漏报又误报——读诗场景"全部通过"不在词表、
否定语境"失败"误命中，run_83d642ca77c2 实证；Guide/Sensor 从未配对）。替代保证：
系统判定块与解读块并排呈现，错误复述不可能冒充系统判定；残余风险（普通用户
忽视分块标签）有意识接受。
"""

from __future__ import annotations

import dataclasses
import re
from typing import Any

from ..contracts import (
    Block,
    Budget,
    Claim,
    Delivery,
    Regime,
    Result,
    RunVerdict,
    StepStatus,
    compose_delivery,
)
from ..grounding import CHECK_DIRECTIVES, CHECK_NUMBERS, number_claims
from ..harness.fold import RunState
from ..llm_text import bounded_observations, clip
from ..logsupport import event, warn
from ..slot_render import render_slots, split_artifact_slots
from .facts_block import render_facts

#: 事实包里最多带几步的兜底（未注入 Budget 时）：预算里是 ``delivery_max_steps``。
SUMMARY_MAX_STEPS = 12
#: 事实包里单条文字（失败原因 / note / 模板摘要）的上限。
SUMMARY_TEXT_CHARS = 600

#: 判定的对外措辞（账本枚举 → 人话；D-058 判定槽位化）。
_VERDICT_LABELS = {
    RunVerdict.COMPLETED: "已完成",
    RunVerdict.FAILED: "失败",
    RunVerdict.CANCELLED: "已取消",
}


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


def _verdict_block(result: Result) -> Block:
    """格子·判定（系统·verified）：Result 模板即判定+步数+失败原因（I8 代码写）。"""

    claim = Claim(kind="verdict", ref="run.verdict", value=clip(result.summary, SUMMARY_TEXT_CHARS * 2))
    return Block(
        kind="verdict",
        text=clip(result.summary, SUMMARY_TEXT_CHARS * 2),
        regime=Regime.VERIFIED,
        claims=(claim,),
    )


def _interpretation_and_artifacts(
    draft: str,
    *,
    resolver: dict[str, dict[str, str]],
    artifacts: dict[str, list[tuple[str, str]]] | None,
    raw_cap: int,
    seqs_by_step: dict[str, tuple[int, ...]],
) -> tuple[Block, list[Block], list[Claim], tuple[int, ...], list[str], list[str]]:
    """格子·解读 + 格子·交付本体（D-057/D-058）。

    制品槽位切分（模型给句柄，代码从档案柜逐字取 + 全文 sha256 引用）→
    残余文本做数字槽位渲染（run.* 判定槽位 + 观测槽位）→ 手写数字登记
    （封闭集，只登记不判定）。返回（解读格, 制品块列表, claims, grounds,
    软因素 reasons, 免责注 bits）。
    """

    residual, artifact_parts, artifact_unresolved = split_artifact_slots(draft, artifacts or {}, excerpt_chars=raw_cap)
    rendered, slots = render_slots(residual, resolver, raw_max_chars=raw_cap)
    prose = number_claims(draft)
    # 畸形槽位 Sensor（D-059）：残余 [[...]] 是语法不合的槽位——封闭集（模式匹配），
    # 与"槽位语法"Guide 配对成立；软失败照投 + 降档，不没收。
    malformed = sorted({m.group(0) for m in re.finditer(r"\[\[[^\]]*\]\]", rendered)})

    claims: list[Claim] = []
    grounds_list: list[int] = []
    for part in artifact_parts:
        step_seqs = seqs_by_step.get(part.step, ())
        claims.append(
            Claim(
                kind="artifact",
                ref=f"artifact:{part.step}:{part.ordinal}",
                value=f"{len(part.text)} 字符",
                seq=step_seqs[0] if step_seqs else None,
                sha256=part.sha256,
            )
        )
        grounds_list.extend(step_seqs)
    for step, field in slots.resolved:
        step_seqs = seqs_by_step.get(step, ())
        claims.append(Claim(kind="slot", ref=f"{step}.{field}", seq=step_seqs[0] if step_seqs else None))
        grounds_list.extend(step_seqs)
    for claim_text in prose:
        claims.append(Claim(kind="prose_number", ref="prose", value=claim_text))
    grounds = tuple(dict.fromkeys(grounds_list))

    unverified_factors = bool(prose or slots.unresolved or artifact_unresolved or malformed)
    interp_regime = Regime.UNVERIFIED if unverified_factors else Regime.GROUNDED
    interpretation = Block(
        kind="interpretation",
        text=rendered,
        regime=interp_regime,
        claims=tuple(claim for claim in claims if claim.kind != "artifact"),
    )
    artifact_claim_by_ref = {claim.ref: claim for claim in claims if claim.kind == "artifact"}
    artifact_blocks = [
        Block(
            kind="artifact",
            text=(
                f"【交付｜制品 {part.step}#{part.ordinal} · sha256:{part.sha256[:16]}…】"
                + (
                    f"（逐字摘录前 {len(part.text)} 字符，全文 {part.full_chars} 字符）"
                    if part.full_chars > len(part.text)
                    else "（逐字）"
                )
                + "\n"
                + part.text
            ),
            regime=Regime.VERIFIED,
            claims=(artifact_claim_by_ref[f"artifact:{part.step}:{part.ordinal}"],),
        )
        for part in artifact_parts
    ]

    soft_reasons: list[str] = []
    note_bits: list[str] = []
    if prose:
        soft_reasons.append("prose_numbers:" + ",".join(prose[:8]))
        note_bits.append("手写数字未核对：" + "、".join(prose[:8]))
    if slots.unresolved:
        soft_reasons.append("slots_unresolved:" + ",".join(slots.unresolved[:8]))
        note_bits.append("槽位缺数据：" + "、".join(slots.unresolved[:8]))
    if artifact_unresolved:
        soft_reasons.append("artifact_unresolved:" + ",".join(artifact_unresolved[:8]))
        note_bits.append("制品缺失：" + "、".join(artifact_unresolved[:8]))
    if malformed:
        soft_reasons.append("slots_malformed:" + ",".join(malformed[:4]))
        note_bits.append("槽位语法未解析：" + "、".join(malformed[:4]))

    return interpretation, artifact_blocks, claims, grounds, soft_reasons, note_bits


def build_run_delivery(
    run: RunState,
    result: Result,
    *,
    summarizer: Any = None,
    budget: Budget | None = None,
    artifacts: dict[str, list[tuple[str, str]]] | None = None,
) -> Delivery:
    """终态 Result → 分格交付（D-058）。

    格子·交付本体与格子·判定恒由系统渲染；解读格仅在 summarizer 可用时；
    regime 由 compose_delivery 取各格最严格。没有总结器/草稿不合格/硬违规时
    不含解读格——纯系统交付（verified）。
    """

    states = run.step_list()
    seqs_by_step = {state.id: tuple(state.evidence_seqs or ()) for state in states}
    #: 事实块由代码写：输入是 fold 投影，模型碰不到（thin-delivery wave S2）。
    facts_text = render_facts(
        run,
        result,
        max_steps=int(getattr(budget, "delivery_max_steps", SUMMARY_MAX_STEPS) or SUMMARY_MAX_STEPS),
        value_chars=int(getattr(budget, "delivery_observation_chars", 2000) or 2000),
    )

    def _with_facts(delivery: Delivery, interpretation: str = "") -> Delivery:
        """事实与解读分家：事实永远在，解读可空（模型挂了也不影响事实）。"""

        return dataclasses.replace(delivery, facts=facts_text, interpretation=interpretation)

    if summarizer is None:
        return _with_facts(compose_delivery([_verdict_block(result)]))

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
        return _with_facts(
            dataclasses.replace(
                compose_delivery([_verdict_block(result)]),
                fallback={"bool": True, "reason": "model_unavailable"},
            )
        )

    text = draft.strip() if isinstance(draft, str) else ""
    if not text:
        warn("delivery downgraded", run=run.run_id, reason="draft_empty")
        return _with_facts(
            dataclasses.replace(
                compose_delivery([_verdict_block(result)]),
                fallback={"bool": True, "reason": "draft_empty"},
            )
        )

    codes = _directive_codes(text)
    if codes:
        warn("delivery downgraded", run=run.run_id, reason="directive", codes=list(codes))
        return _with_facts(
            dataclasses.replace(
                compose_delivery([_verdict_block(result)]), fallback={"bool": True, "reason": "directive"}
            )
        )

    # 格子·解读 + 格子·交付本体：槽位渲染（run.* 判定槽位 + 观测槽位）与制品切分；
    # 手写数字（残余文本）只登记不判定（封闭集，Guide=数字槽位化，配对成立）。
    resolver = {}
    for state in states:
        obs = dict(state.observations or {})
        # 按模型所见的事实包形状构造：观测嵌套在 observations 键下（模型写
        # [[步.observations.字段]]），同时保留顶层别名（[[步.字段]] 双兼容）。
        resolver[state.id] = {**obs, "observations": obs, "id": state.id}
    resolver["run"] = {
        "verdict": _VERDICT_LABELS.get(result.verdict, result.verdict.value),
        "steps_passed": str(sum(1 for state in states if state.status == StepStatus.PASSED)),
        "steps_total": str(len(states)),
    }
    raw_cap = int(getattr(budget, "delivery_observation_chars", 2000) or 2000)
    interpretation, artifact_blocks, claims, grounds, soft_reasons, note_bits = _interpretation_and_artifacts(
        text, resolver=resolver, artifacts=artifacts, raw_cap=raw_cap, seqs_by_step=seqs_by_step
    )

    blocks = [*artifact_blocks, _verdict_block(result), interpretation]
    checks = (CHECK_DIRECTIVES, CHECK_NUMBERS) if not soft_reasons else (CHECK_DIRECTIVES,)

    if soft_reasons:
        # 格子·声明（系统）：软因素如实列清单（诚实软失败，D-055/D-057）。
        note = f"（注：以下内容未经核对——{'；'.join(note_bits)}。以工具原始数据为准，详情见后端日志。）"
        blocks.append(Block(kind="declaration", text=note, regime=Regime.VERIFIED))
        warn("delivery unverified", run=run.run_id, reason=";".join(soft_reasons))
    else:
        event(
            "delivery grounded",
            run=run.run_id,
            chars=len(interpretation.text),
            grounds=len(grounds),
            slots=len(artifact_blocks),
        )

    delivery = compose_delivery(blocks, checks=checks)
    if soft_reasons:
        delivery = dataclasses.replace(delivery, fallback={"bool": False, "reason": ";".join(soft_reasons)})
    return _with_facts(delivery, text)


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
