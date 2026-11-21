"""建议侧合规闸门 advice.v8.3（纯确定性对账，不调用模型）。

本文件只有三条**对账**规则，检查"引用与证据对不对得上"：

``advice.no_citation`` / ``advice.citation_unresolved`` / ``advice.evidence_incomplete``。

**数字对账已退役（D-057）**：数字的诚实由槽位渲染（:mod:`jagent.slot_render`）
构造性保证——用户可见数字只有代码从观测填入的才 grounded；模型手写数字由
Session 以 ``grounding.number_claims`` 登记并降档 unverified（照投 + 免责注）。
散文数字的写法不可穷举，逐字对账是一场打不赢的军备竞赛（Build to Remove）。

"该不该说"的语义判断已随 judge 全局移除（D-053）：LLM 厂商的安全策略是唯一防线。

**违规分级（D-057）**：:data:`SOFT_VIOLATION_CODES`（no_citation /
citation_unresolved）是**准确性类**——Session 照投建议并降档 unverified +
免责注；不在此集合的（evidence_incomplete）是**硬边界**——退通用框架，
不给结论。

``mode`` / ``partial`` 由本组件推导，调用方（Session / 模型）都不设置：

- **没有证据要求**（``plan is None`` / ``plan.evidence_requires`` 为空） ->
  ``framework``（跳过 T1）；
- **有证据要求但没齐**——包括 ``evidence is None``（"没有证据包"不等于
  "没有证据要求"）—— -> ``insufficient_evidence``；
- 其余 -> ``grounded``（**无论 T1 是否通过**，诊断上要和"证据不齐"分开）。

``partial`` 与 ``mode`` 正交：存在一个 ``status != "ok"`` 且 ``Step.required``
为 ``False`` 的步骤时 ``partial=True``，``mode`` 不变。"非必需"只由
``Step.required`` 表达，``evidence_requires`` 只服务 ``evidence_incomplete``
（D-013）。
"""

from __future__ import annotations

import json
import re
from typing import Any

from ..contracts import (
    Advice,
    Citation,
    EvidenceBundle,
    EvidenceItem,
    Fallback,
    GateMode,
    GateVerdict,
    Plan,
    Violation,
)
from ..evidence import missing
from ..grounding import number_claims

RULESET = "advice.v8.3"

#: 随包发布的策略文档版本。改它必须同时在偏差台账登记（check_invariants 第 6 条）。
POLICY_VERSION = "2"

#: T1 的三个 rule_id。invariant 3 逐字比对这三个字面量，改集合必须同 commit 改脚本。
_RULE_NO_CITATION = "advice.no_citation"
_RULE_CITATION_UNRESOLVED = "advice.citation_unresolved"
_RULE_EVIDENCE_INCOMPLETE = "advice.evidence_incomplete"

_CODE_NO_CITATION = "ADVICE_NO_CITATION"
_CODE_CITATION_UNRESOLVED = "ADVICE_CITATION_UNRESOLVED"
_CODE_EVIDENCE_INCOMPLETE = "ADVICE_EVIDENCE_INCOMPLETE"

#: 准确性类违规（D-057）：Session 照投建议 + 降档 unverified + 免责注；
#: 不在此集合的违规（evidence_incomplete）是硬边界——退通用框架，不给结论。
SOFT_VIOLATION_CODES = frozenset({_CODE_NO_CITATION, _CODE_CITATION_UNRESOLVED})

#: ``evidence_incomplete`` 的兜底 reason：reason 是违规语义，不是 rule_id。
_FALLBACK_EVIDENCE_INCOMPLETE = "evidence_incomplete"


def reviewable_text(advice: Advice) -> str:
    """会渲染给用户的全部字段（RVW-02）：Session 用它登记手写数字声明（D-057）。"""

    return "\n".join(
        part for part in (advice.body, *advice.framework, *advice.info, *advice.risks, *advice.sources) if part
    )


def _violation(code: str, rule_id: str, detail: str) -> Violation:
    return Violation(code=code, rule_id=rule_id, detail=detail)


# --------------------------------------------------------------------------- #
# reply 侧扫描（独立 profile，不属于 advice T1）
# --------------------------------------------------------------------------- #

#: reply 的规则 id 用 ``reply.*`` 命名空间。v8.1 的四条语义规则已从建议闸门
#: 删除，这里保留的是 reply（闲聊直答）自己的兜底扫描；它不构成 advice T1
#: 的第 5/6 条规则。
_REPLY_RULES: dict[str, str] = {
    "REPLY_DIRECTIVE": "reply.directive",
    "REPLY_UNSOURCED_CLAIM": "reply.unsourced_claim",
}

#: 指令性表述：出现即视为替用户下动作指令。
_DIRECTIVE = re.compile(
    r"买入|卖出|建议买|建议卖|全仓|清仓|加仓|减仓|抄底|梭哈|满仓|杀入"
    r"|稳赚|必赚|包赚|必涨|稳赢|保本保息|无风险套利|闭眼买"
)


#: reply 侧需要溯源的数字声明：百分比、四位年份、金额、倍数、小数。
def scan_reply(text: str) -> tuple[Violation, ...]:
    """reply 模式（无需工具的直接回答）的合规扫描。

    reply 不走 AdviceGate 的 T1 对账（闲聊没有证据包），但指令性表述与
    无来源数字声明同样不允许绕过闸门：命中即拦截，投递走兜底文本。
    """

    violations: list[Violation] = []
    directive = _DIRECTIVE.search(text)
    if directive is not None:
        violations.append(
            _violation(
                "REPLY_DIRECTIVE",
                _REPLY_RULES["REPLY_DIRECTIVE"],
                f"回答出现指令性表述：{directive.group(0)}",
            )
        )
    claims = number_claims(text)
    if claims:
        violations.append(
            _violation(
                "REPLY_UNSOURCED_CLAIM",
                _REPLY_RULES["REPLY_UNSOURCED_CLAIM"],
                f"回答出现数字声明「{claims[0]}」但没有可核对来源",
            )
        )
    return tuple(violations)


def _resolve(evidence: EvidenceBundle, citation: Citation) -> tuple[EvidenceItem | None, list[str]]:
    """步骤级引用解析（D-056）。

    引用的语义是"这条结论来自哪个**已产出证据的步骤**"——粒度是步骤，
    不是字段路径。MCP 载荷的嵌套形状不固定、模型输出的路径写法也不定型，
    字段级路径核对等于无限穷举（I4 同族）；内容正确性由数字对账兜底
    （该步骤的全部观测进入允许数字池），字段路径只作为给人看的来源标注。

    解析成功 = 步骤真实存在于证据包中、**已通过**（status == "ok"；失败步骤的
    stderr/错误文本是不可信输出，不能进数字池——D-056 补口，评审发现），
    且至少有一条非空观测；返回该步骤的全部观测文本（供数字对账取数）。
    """
    if not citation.step_id or not citation.field:
        return None, []
    for item in evidence.items:
        if item.step_id != citation.step_id:
            continue
        if item.status != "ok":
            return None, []
        values = [_observation_text(value) for value in item.observations.values() if value]
        if not values:
            return None, []
        return item, values
    return None, []


def _observation_text(value: Any) -> str:
    """观测值 → 参与数字对账的文本：dict/list 是 JSON 载荷（MCP data），
    原样序列化以便数字等价匹配；其余按字符串。"""
    if isinstance(value, str):
        return value
    try:
        return json.dumps(value, ensure_ascii=False)
    except (TypeError, ValueError):
        return str(value)


def _is_partial(plan: Plan, evidence: EvidenceBundle) -> bool:
    """``partial`` = 存在 ``status != "ok"`` 且 ``Step.required is False`` 的步骤。

    "非必需"只由 ``Step.required`` 表达（contracts.py:239）；``evidence_requires``
    只服务 ``evidence_incomplete``，不参与 ``partial`` 推导（D-013）。
    """

    required = {step.id: step.required for step in plan.steps}
    return any(item.status != "ok" and required.get(item.step_id) is False for item in evidence.items)


# --------------------------------------------------------------------------- #
# AdviceGate
# --------------------------------------------------------------------------- #


class AdviceGate:
    """建议侧闸门（纯确定性 T1 对账）。artifact reader 由构造函数注入。"""

    profile: str = "advice"
    ruleset: str = RULESET

    def __init__(self, *, policy_version: str = POLICY_VERSION) -> None:
        self._policy_version = policy_version

    def check(
        self,
        advice: Advice,
        evidence: EvidenceBundle | None = None,
        plan: Plan | None = None,
        *,
        framework_only: bool = False,
    ) -> GateVerdict:
        """审一条建议。

        ``framework_only`` 是 Session 现有的调用形状（``app/session.py`` 传
        ``framework_only=False``）。v8.2 的证据由 D 在 wiring 层接进来之前，
        这里**接受但忽略**它，否则旧调用点会直接崩；不要把它当作模式来源。
        """

        del framework_only  # 临时兼容 Session 的旧调用形状；mode 由 evidence 推导

        effective_plan = plan if plan is not None else Plan(steps=())
        #: framework 的唯一判据是"没有证据要求"（advise / 空计划 / 槽位不齐），
        #: 不是"没拿到证据包"：后者在有 evidence_requires 时按"没齐"处理（I-G3）。
        requires = tuple(plan.evidence_requires) if plan is not None else ()
        violations: list[Violation] = []
        fallback: Fallback | None = None

        if not requires:
            mode = GateMode.FRAMEWORK
            # partial 与 mode 正交：即使框架模式，只要拿得到证据包，
            # 非必需步失败仍要如实标记；没有证据包就无从判断，按 False。
            partial = _is_partial(effective_plan, evidence) if evidence is not None else False
        else:
            unmet = missing(effective_plan, evidence)
            partial = _is_partial(effective_plan, evidence) if evidence is not None else False
            if evidence is None or unmet:
                # "没有证据包"不等于"没有证据要求"：声明了要求就必须对账。
                mode = GateMode.INSUFFICIENT
                detail = "缺少证据：" + "、".join(f"{req.step_id}.{req.field}" for req in (unmet or ()))
                violations.append(_violation(_CODE_EVIDENCE_INCOMPLETE, _RULE_EVIDENCE_INCOMPLETE, detail))
                fallback = Fallback(reason=_FALLBACK_EVIDENCE_INCOMPLETE, detail=detail)
                # evidence is None 时没有可解析的观测，citation/number 对账无输入。
                if evidence is not None:
                    violations.extend(self._reconcile(advice, evidence, mode))
            else:
                mode = GateMode.GROUNDED
                violations.extend(self._reconcile(advice, evidence, mode))

        if fallback is None and violations:
            first = violations[0]
            fallback = Fallback(reason=first.code, detail=first.detail)

        return GateVerdict(
            profile=self.profile,
            passed=not violations,
            violations=tuple(violations),
            ruleset=self.ruleset,
            mode=mode,
            partial=partial,
            fallback=fallback,
            citations=advice.refs,
        )

    # ------------------------------------------------------------------ T1 --
    def _reconcile(self, advice: Advice, evidence: EvidenceBundle, mode: str) -> list[Violation]:
        violations: list[Violation] = []

        if mode == "grounded" and not advice.refs:
            violations.append(
                _violation(
                    _CODE_NO_CITATION,
                    _RULE_NO_CITATION,
                    "grounded 建议的 refs 为空：有数据的结论必须引用至少一条真实观测",
                )
            )

        resolved: list[tuple[Citation, EvidenceItem, list[str]]] = []
        for citation in advice.refs:
            item, values = _resolve(evidence, citation)
            if item is None or not values:
                violations.append(
                    _violation(
                        _CODE_CITATION_UNRESOLVED,
                        _RULE_CITATION_UNRESOLVED,
                        f"引用解析不到：{citation.step_id}（步骤未通过或无有效观测）",
                    )
                )
                continue
            resolved.append((citation, item, values))

        return violations
