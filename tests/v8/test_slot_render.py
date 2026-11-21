"""槽位渲染（D-057）：用户可见数字的唯一合法通道。

规则一句话：**用户看到的数字，只有代码从事实填进来的才算"已核对"；
模型手写的数字一律"未核验"（照投 + 免责注）；指令句硬拦。**

场景（BDD）：
- 草稿引用真实观测 → 槽位被事实值替换，resolved 记录溯源；
- 模型要两位小数 → 代码做 ROUND_HALF_UP（11.33098700 → 11.33），语法永不认"手写舍入"；
- 槽位引用不存在的步骤/字段 → 替换为"（数据缺失）"并记 unresolved，**不抛异常**；
- 观测值非数值却带了 .Nf 格式 → 同上（unresolved）；
- 草稿没有槽位 → 原样返回（空报告）。
"""

from __future__ import annotations

from jagent.slot_render import MISSING, render_slots

_RESOLVER = {
    "s1": {"content": "hello"},
    "s2": {"ratio": "11.33098700", "na": "N/A"},
}


def test_slot_resolved_from_observation() -> None:
    """引用真实观测 → 原样替换并记录溯源。"""

    out, report = render_slots("读取了 [[s1.content]]，完成。", _RESOLVER)
    assert out == "读取了 hello，完成。"
    assert report.resolved == (("s1", "content"),)
    assert report.unresolved == ()


def test_slot_formats_number_with_code_rounding() -> None:
    """两位小数由代码舍入：11.33098700 → 11.33（ROUND_HALF_UP）。"""

    out, report = render_slots("同比增长 [[s2.ratio:.2f]]%", _RESOLVER)
    assert out == "同比增长 11.33%"
    assert report.resolved == (("s2", "ratio"),)
    assert report.unresolved == ()


def test_slot_with_format_on_non_numeric_is_unresolved() -> None:
    """非数值带 .Nf → （数据缺失）+ unresolved，不抛异常。"""

    out, report = render_slots("指标 [[s2.na:.2f]] 未知。", _RESOLVER)
    assert out == f"指标 {MISSING} 未知。"
    assert report.unresolved == ("s2.na",)


def test_slot_referencing_missing_step_is_unresolved() -> None:
    """引用不存在的步骤（如跨会话污染）→ （数据缺失）+ unresolved。"""

    out, report = render_slots("标的是 [[s9.code]]。", _RESOLVER)
    assert out == f"标的是 {MISSING}。"
    assert report.unresolved == ("s9.code",)


def test_draft_without_slots_passes_through() -> None:
    """没有槽位的纯措辞草稿 → 原样返回，空报告。"""

    out, report = render_slots("读取完成，一切正常。", _RESOLVER)
    assert out == "读取完成，一切正常。"
    assert report.resolved == ()
    assert report.unresolved == ()


def test_mixed_slots_resolved_and_unresolved() -> None:
    """混合场景：resolved 与 unresolved 各自归位，unresolved 去重。"""

    draft = "[[s1.content]] 与 [[s9.x]] 与 [[s9.x]]。"
    out, report = render_slots(draft, _RESOLVER)
    assert out == f"hello 与 {MISSING} 与 {MISSING}。"
    assert report.resolved == (("s1", "content"),)
    assert report.unresolved == ("s9.x",)
