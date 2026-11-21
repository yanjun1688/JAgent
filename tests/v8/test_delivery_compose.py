"""交付组合器（D-058）：分块 → Delivery 的纯函数装配。

场景（BDD）：
- Given 判定块（verified）+ 解读块（grounded，槽位数字已核对），
- When 组装，Then 交付 regime = GROUNDED（取最严格），grounds = claims 里 seq 的
  有序并集（派生兼容字段），text 按格序拼接；
- Given 任一格 unverified，Then 整条交付 unverified（最严格纪律）；
- Given 全系统块（无解读格），Then 交付 verified；
- Given 空块列表，Then 空文本 verified 交付。
"""

from __future__ import annotations

from jagent.contracts import Block, Claim, Regime, compose_delivery


def test_verdict_and_grounded_interpretation_compose_to_grounded() -> None:
    verdict_claim = Claim(kind="verdict", ref="run.verdict", value="1/1 步通过")
    slot_claim = Claim(kind="slot", ref="s1.content", value="17.19", seq=5)
    blocks = (
        Block(kind="verdict", text="1/1 步通过", regime=Regime.VERIFIED, claims=(verdict_claim,)),
        Block(
            kind="interpretation",
            text="读取完成：文件数值 17.19。",
            regime=Regime.GROUNDED,
            claims=(slot_claim,),
        ),
    )

    delivery = compose_delivery(blocks, checks=("directives.absent", "numbers.grounded"))

    assert delivery.regime is Regime.GROUNDED
    assert delivery.text == "1/1 步通过\n\n读取完成：文件数值 17.19。"
    assert delivery.checks == ("directives.absent", "numbers.grounded")
    assert delivery.grounds == (5,), "grounds 是 claims 里 seq 的派生并集"
    assert delivery.claims == (verdict_claim, slot_claim)
    assert delivery.blocks == blocks


def test_any_unverified_block_makes_the_delivery_unverified() -> None:
    blocks = (
        Block(kind="verdict", text="0/1 步通过；失败", regime=Regime.VERIFIED),
        Block(kind="interpretation", text="模型认为……99.9%。", regime=Regime.UNVERIFIED),
    )

    delivery = compose_delivery(blocks, checks=("directives.absent",))

    assert delivery.regime is Regime.UNVERIFIED
    assert delivery.grounds == ()


def test_all_system_blocks_compose_to_verified() -> None:
    blocks = (Block(kind="verdict", text="1/1 步通过", regime=Regime.VERIFIED),)

    delivery = compose_delivery(blocks)

    assert delivery.regime is Regime.VERIFIED
    assert delivery.text == "1/1 步通过"


def test_empty_blocks_compose_to_verified_empty() -> None:
    delivery = compose_delivery(())
    assert delivery.regime is Regime.VERIFIED
    assert delivery.text == ""
    assert delivery.claims == ()
    assert delivery.grounds == ()
