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

from jagent.slot_render import MISSING, render_slots, split_artifact_slots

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


# --------------------------------------------------------------------------- #
# 制品引用通道（D-058）：[[step.artifact:N]]——模型给看得见的句柄，代码逐字渲染
# --------------------------------------------------------------------------- #


def test_artifact_slot_resolves_to_verbatim_excerpt_with_hash() -> None:
    """已解析：逐字摘录 + 全文 sha256 引用（审计可回查）。"""

    artifacts = {"s1": [("abcd1234abcd1234abcd1234abcd1234", "《读李义山集》全文")]}
    out, parts, unresolved = split_artifact_slots("为您取到：[[s1.artifact:0]] 请查收。", artifacts)

    # 残余文本只留位置标记（内容由交付本体块独家承载，其中的数字不算手写）
    assert "（交付本体：制品 s1#0，见上）" in out
    assert "《读李义山集》全文" not in out
    assert len(parts) == 1
    assert parts[0].step == "s1" and parts[0].ordinal == 0
    assert parts[0].text == "《读李义山集》全文"
    assert parts[0].sha256 == "abcd1234abcd1234abcd1234abcd1234"
    assert parts[0].full_chars == len("《读李义山集》全文")
    assert unresolved == ()


def test_artifact_slot_truncates_with_explicit_boundary() -> None:
    """超长制品：逐字摘录 + 明确的截断边界声明（承诺是所引必逐字，不是全量）。"""

    artifacts = {"s1": [("a" * 64, "x" * 3000)]}
    out, parts, unresolved = split_artifact_slots("[[s1.artifact:0]]", artifacts, excerpt_chars=2000)

    assert len(parts[0].text) == 2000
    assert parts[0].full_chars == 3000, "截断边界由块头声明（full_chars）"
    assert "（交付本体：制品 s1#0，见上）" in out
    assert unresolved == ()


def test_artifact_slot_unresolved_is_soft() -> None:
    """序号越界/步骤不存在 →（数据缺失）+ unresolved，软失败照投。"""

    out, parts, unresolved = split_artifact_slots("交付：[[s1.artifact:2]]", {"s1": [("h", "x")]})
    assert MISSING in out
    assert unresolved == ("s1.artifact:2",)
    assert parts == ()



def test_run_level_slots_render_verdict_and_steps() -> None:
    """run.* 判定槽位（D-058）：verdict 渲染人话、步数渲染计数。"""

    resolver = {"run": {"verdict": "已完成", "steps_passed": "3", "steps_total": "3"}}
    out, report = render_slots(
        "本次运行 [[run.verdict]]（[[run.steps_passed]]/[[run.steps_total]] 步）。", resolver
    )
    assert out == "本次运行 已完成（3/3 步）。"
    assert report.resolved == (("run", "verdict"), ("run", "steps_passed"), ("run", "steps_total"))


def test_duplicate_slots_resolve_to_single_claims() -> None:
    """同一槽位引用两次 → resolved 去重（claims 不重复登记）。"""

    resolver = {"s1": {"content": "hello"}}
    out, report = render_slots("前 [[s1.content]] 中 [[s1.content]] 后。", resolver)
    assert out == "前 hello 中 hello 后。"
    assert report.resolved == (("s1", "content"),)
    assert report.unresolved == ()
