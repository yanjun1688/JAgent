"""T1 对账：advice.v8.3 的三条确定性问题（D-057：数字对账已退役，由槽位渲染接管）。"""

from __future__ import annotations

from jagent.contracts import Fallback
from jagent.gate.rules import AdviceGate

from .support import advice, bundle, cite, item, plan, req


def _rule_ids(verdict) -> list[str]:
    return [violation.rule_id for violation in verdict.violations]


# --------------------------------------------------------------------------- #
# #1 grounded 模式 refs 为空 -> no_citation
# --------------------------------------------------------------------------- #

def test_grounded_advice_without_refs_is_no_citation() -> None:
    verdict = AdviceGate().check(
        advice(body="只给结论，不列来源。"),
        bundle(item("s1", {"data.pe": "45"})),
        plan(req("s1", "data.pe")),
    )

    assert verdict.passed is False
    assert _rule_ids(verdict) == ["advice.no_citation"]
    assert verdict.mode == "grounded"
    assert verdict.fallback == Fallback(
        reason="ADVICE_NO_CITATION", detail=verdict.violations[0].detail
    )


def test_evidence_without_requirements_is_framework_not_grounded() -> None:
    """#18：空计划 / 无 evidence_requires => framework，跳过 T1，不触发 no_citation。"""

    verdict = AdviceGate().check(
        advice(body="只给通用框架，不给具体结论。"),
        bundle(item("s1", {"data.pe": "45"})),
        plan(),
    )

    assert verdict.passed is True
    assert verdict.violations == ()
    assert verdict.mode == "framework"


# --------------------------------------------------------------------------- #
# #2 引用 step_id 不存在 / #3 引用 field 为空值 -> citation_unresolved
# --------------------------------------------------------------------------- #

def test_citation_to_unknown_step_is_unresolved() -> None:
    verdict = AdviceGate().check(
        advice(body="PE 45。", refs=(cite("s9", "data.pe"),)),
        bundle(item("s1", {"data.pe": "45"})),
        plan(req("s1", "data.pe")),
    )

    assert verdict.passed is False
    assert _rule_ids(verdict) == ["advice.citation_unresolved"]


def test_fabricated_number_no_longer_blocks_the_gate() -> None:
    """D-057：数字对账退役——编造数字（PE 45 不在观测里）不再是闸门违规。

    数字诚实由槽位渲染构造性保证（引用即槽位，代码填数）+ Session 以
    ``number_claims`` 登记手写数字并降档 unverified（照投 + 免责注）。
    """
    verdict = AdviceGate().check(
        advice(body="PE 45。", refs=(cite("s1", "data.pe"),)),
        bundle(item("s1", {"stdout": "ok", "data.pe": ""})),
        plan(req("s1", "stdout")),
    )

    assert verdict.passed is True
    assert verdict.violations == ()
    assert verdict.mode == "grounded"


# --------------------------------------------------------------------------- #
# #4/#5 数字对账退役：散文数字（编造、未引用步骤的）一律不再是闸门违规
# --------------------------------------------------------------------------- #

def test_number_rules_are_retired_from_the_gate() -> None:
    verdict = AdviceGate().check(
        advice(body="当前 PE 为 52，预计涨幅 87%。以下 3 点建议。", refs=(cite("s1", "data.pe"),)),
        bundle(item("s1", {"data.pe": "45"})),
        plan(req("s1", "data.pe")),
    )

    assert verdict.passed is True
    assert verdict.violations == (), "数字对账已退役（D-057）：散文数字由 unverified 标注接管"


# --------------------------------------------------------------------------- #
# #7 evidence_requires 少一项 -> evidence_incomplete + insufficient_evidence
# --------------------------------------------------------------------------- #

def test_missing_requirement_is_evidence_incomplete() -> None:
    verdict = AdviceGate().check(
        advice(body="PE 45。", refs=(cite("s1", "data.pe"),)),
        bundle(item("s1", {"data.pe": "45"})),
        plan(req("s1", "data.pe"), req("s2", "stdout")),
    )

    assert verdict.passed is False
    assert _rule_ids(verdict) == ["advice.evidence_incomplete"]
    assert verdict.mode == "insufficient_evidence"
    assert "s2.stdout" in verdict.violations[0].detail


# --------------------------------------------------------------------------- #
# #8 引用齐全、无未接地数字 -> 通过
# --------------------------------------------------------------------------- #

def test_clean_grounded_advice_passes() -> None:
    verdict = AdviceGate().check(
        advice(
            body="估值偏高，主要风险在需求端。",
            refs=(cite("s1", "data.pe"),),
            framework=("先核对口径，再看时间点。",),
        ),
        bundle(item("s1", {"data.pe": "45"})),
        plan(req("s1", "data.pe")),
    )

    assert verdict.passed is True
    assert verdict.violations == ()
    assert verdict.mode == "grounded"
