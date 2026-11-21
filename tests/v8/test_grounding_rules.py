"""数字声明登记（D-057 后的 grounding 残留面）：number_claims 只登记不判定。

数字对账语法（抽取/豁免/等价写法）已随 D-057 退役——"什么算同一个数"的问题
由槽位渲染构造性消灭（数字不再由模型手写）。这里只钉登记行为本身。
"""

from __future__ import annotations

from jagent import grounding


def test_number_claims_reports_unit_numbers_only() -> None:
    """带计量单位的数字才登记：纯计数与日期不是声明。"""

    claims = grounding.number_claims("价格 17.19 元，涨幅 3.2%，共 3 步，2024-01-02 完成。")
    assert any("17.19" in c for c in claims)
    assert any("3.2%" in c for c in claims)
    assert len(claims) == 2, f"只登记带单位的数字声明：{claims}"


def test_number_claims_covers_money_and_multiples() -> None:
    claims = grounding.number_claims("市值 1234.56 元，约 6.8 万，占 3 成。")
    assert any("1234.56 元" in c for c in claims)
    assert any("6.8 万" in c for c in claims)
    assert any("3 成" in c for c in claims)
