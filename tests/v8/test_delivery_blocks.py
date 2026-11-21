"""交付分块契约（D-058）：分格子交付的机读结构。

规则一句话：用户看到的数字，只有代码从事实填进来的才算"已核对"（槽位渲染）；
模型手写的数字一律"未核验"（照投 + 免责注）；指令句硬拦。

场景（BDD）：
- Given 一组分块（系统块 verified / 模型解读块 unverified），
- When 组装成 Delivery 并经 ``delivery_dict`` 序列化，
- Then blocks/claims 全程机读在场：claim → seq（grounds）→ regime 可逐条追溯；
- Given 旧代码构造的 Delivery（无 blocks/claims），
- Then 序列化仍然成立（空列表），不破坏任何既有消费方。
"""

from __future__ import annotations

from jagent.contracts import Block, Claim, Delivery, Regime
from jagent.app.report_delivery import delivery_dict


def test_mixed_delivery_serializes_claims_and_blocks() -> None:
    """系统判定块 + 模型解读块混合：claim→seq→regime 全程机读。"""

    verdict_claim = Claim(kind="verdict", ref="run.verdict", value="已完成")
    slot_claim = Claim(kind="slot", ref="s1.content", value="17.19", seq=5)
    prose_claim = Claim(kind="prose_number", ref="prose", value="99.9%")

    blocks = (
        Block(kind="verdict", text="判定：已完成 · 1/1 步通过", regime=Regime.VERIFIED, claims=(verdict_claim,)),
        Block(
            kind="interpretation",
            text="数据如上，模型认为……99.9%。",
            regime=Regime.UNVERIFIED,
            claims=(prose_claim,),
        ),
    )
    delivery = Delivery(
        text="\n\n".join(block.text for block in blocks),
        regime=Regime.UNVERIFIED,
        checks=("directives.absent",),
        grounds=(5,),
        blocks=blocks,
        claims=(verdict_claim, slot_claim, prose_claim),
    )

    payload = delivery_dict(delivery)

    assert payload["regime"] == "unverified"
    assert payload["grounds"] == [5], "grounds 是 claims 里 seq 的派生并集"
    assert [c["kind"] for c in payload["claims"]] == ["verdict", "slot", "prose_number"]
    assert payload["claims"][1] == {
        "kind": "slot",
        "ref": "s1.content",
        "value": "17.19",
        "seq": 5,
    }
    assert [b["kind"] for b in payload["blocks"]] == ["verdict", "interpretation"]
    assert payload["blocks"][0]["regime"] == "verified"
    assert payload["blocks"][1]["regime"] == "unverified"
    assert payload["blocks"][1]["claims"] == [{"kind": "prose_number", "ref": "prose", "value": "99.9%"}]


def test_prose_claim_has_no_seq() -> None:
    """手写数字声明：没有事件 seq 可指（它不来自账本）——这正是它 unverified 的原因。"""

    claim = Claim(kind="prose_number", ref="prose", value="99.9%")
    assert claim.seq is None


def test_legacy_delivery_without_blocks_still_serializes() -> None:
    """向后兼容：旧构造（无 blocks/claims）序列化不炸，字段为空列表。"""

    delivery = Delivery(text="1/1 步通过", regime=Regime.VERIFIED)
    payload = delivery_dict(delivery)

    assert payload["regime"] == "verified"
    assert payload["blocks"] == []
    assert payload["claims"] == []
