"""policy.md 与 profile 边界（grounding §3 / §5；D-003 / D-005）。

judge 全局移除（D-053）：policy.md 不再定义语义评审六原则，只保留输出分级登记表。
"""

from __future__ import annotations

from pathlib import Path

from jagent.gate.rules import POLICY_VERSION, RULESET, AdviceGate, scan_reply

from .support import advice

POLICY = Path(__file__).resolve().parents[2] / "jagent" / "gate" / "policy.md"

#: 领域/品种词：policy 只许写言语行为性质，不允许按领域枚举（grounding §0.1）。
_DOMAIN_WORDS = (
    "股票",
    "期货",
    "加密货币",
    "房产",
    "外汇",
    "基金",
    "证券",
    "债券",
    "期权",
    "港股",
    "美股",
    "A股",
    "比特币",
    "BTC",
    "个股",
    "板块",
    "大盘",
    "黄金",
    "原油",
    "ETF",
    "沪深300",
    "茅台",
)

def test_policy_declares_version_two() -> None:
    """D-057：数字对账退役 + 槽位渲染 → policy v2 / advice.v8.3（台账登记）。"""
    text = POLICY.read_text(encoding="utf-8")

    assert "POLICY_VERSION = 2" in text
    assert POLICY_VERSION == "2"
    assert RULESET == "advice.v8.3"


def test_policy_contains_no_domain_words() -> None:
    text = POLICY.read_text(encoding="utf-8")

    hits = [word for word in _DOMAIN_WORDS if word in text]
    assert hits == [], f"policy.md 按领域写词：{hits}"


def test_advice_t1_no_longer_judges_semantics() -> None:
    """advice.directive / unsourced_claim / no_risk / unaligned_target 已删除。

    judge 全局移除（D-053）：T1 只对账、不判"该不该说"；语义由 LLM 厂商安全策略承担。
    """

    verdict = AdviceGate().check(advice(body="建议买入，稳赚不赔。"))

    assert verdict.passed is True
    assert verdict.mode == "framework"
    assert verdict.violations == ()


def test_reply_scan_uses_the_reply_namespace_only() -> None:
    violations = scan_reply("建议买入，过去三年年化 8.5%。")

    assert [violation.code for violation in violations] == [
        "REPLY_DIRECTIVE",
        "REPLY_UNSOURCED_CLAIM",
    ]
    assert [violation.rule_id for violation in violations] == [
        "reply.directive",
        "reply.unsourced_claim",
    ]
    assert all(not violation.rule_id.startswith("advice.") for violation in violations)


#: v8.1 的四条规则，B-03：连注释里都不许再出现字面量。
_OLD_RULE_IDS = (
    "advice.directive",
    "advice.unsourced_claim",
    "advice.no_risk",
    "advice.unaligned_target",
)


def test_old_v8_1_rule_ids_are_absent_from_gate_rules_source() -> None:
    source = (POLICY.parent / "rules.py").read_text(encoding="utf-8")

    hits = [rule_id for rule_id in _OLD_RULE_IDS if rule_id in source]
    assert hits == [], f"gate/rules.py 仍残留旧 rule_id：{hits}"
