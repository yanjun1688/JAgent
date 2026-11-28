"""thin-delivery（D-060/D-061/D-062）真实 LLM E2E：第二组五条不同场景。

    pytest tests/e2e_live/test_blocks_scenarios_e2e.py -m llm -s

与第一组（test_delivery_blocks_e2e）互补的新场景。历史注记：本文件原为
D-058/D-059 分格交付第二组，那套契约已随 thin-delivery 退役（D-084⑨ 再基线）：

1. compare_two_files——双文件对比（多步 gather + E19 建议）；
2. artifact_plus_numbers——诗与数字混合交付；
3. multi_turn_reread——多轮同话题重新取数解读（数字在本轮证据合法在场）；
4. summarize_numbers——总结任务：数字留在事实块/证据里，交付本身有效即可；
5. cancel_gated_run——边界取消（D-028 e2e 首验：在跑步跑完、未开步不开）。

断言全部为**现行结构性契约**（事实块/解读/交付字段/事件），对模型措辞保持宽容；
对依赖模型行为的分支用显式 skip 说明，不静默。
"""

from __future__ import annotations

import shutil
import sys
import time

import pytest

from tests.e2e_live.test_delivery_blocks_e2e import (
    _build,
    _delivery_of,
    _events_of,
    _last_delivered,
)

pytestmark = pytest.mark.llm


def _log(message: str = "") -> None:
    print(message, file=sys.__stdout__, flush=True)


def test_e2e_compare_two_files_gather(tmp_path) -> None:
    """场景 1（多步 gather）：双文件对比 → ≥2 步取数 + 建议交付 + 数字在场。"""
    app, _capture = _build(tmp_path)
    started = time.perf_counter()
    try:
        (tmp_path / "ws" / "a.md").write_text(
            "产品 A：当前单价 100 元，月销量 400 件，单位成本 60 元，月利润 16000 元。\n", encoding="utf-8"
        )
        (tmp_path / "ws" / "b.md").write_text(
            "产品 B：当前单价 80 元，月销量 200 件，单位成本 55 元，月利润 5000 元。\n", encoding="utf-8"
        )
        _log("=" * 72)
        outcome = app.session.handle_turn("读一下 a.md 和 b.md，对比两个产品的盈利情况，哪个更值得加大投入？")
        _log(f"[状态] {outcome.status} · [耗时] {time.perf_counter() - started:.1f}s")
        assert outcome.status == "answered", f"status={outcome.status}: {outcome.text}"

        plans = [(event.payload.get("plan") or {}).get("steps", []) for event in _events_of(app, "plan.proposed")]
        flat = [s for steps in plans for s in steps]
        assert len(plans) >= 1 and len(flat) >= 2, f"计划步数不足：{len(flat)}"

        delivery = _delivery_of(_last_delivered(app))
        assert delivery.get("facts"), "建议交付缺事实块"
        for marker in ("400", "200"):
            assert marker in (delivery.get("facts") or ""), f"取数数字 {marker} 不在事实块里"
        _log(f"[facts] {(delivery.get('facts') or '')[:200]}")
    finally:
        app.close()
        shutil.rmtree(tmp_path, ignore_errors=True)


def test_e2e_artifact_plus_numbers_mixed_delivery(tmp_path) -> None:
    """场景 2：诗（文件内容）与行情（数字）混合交付——两者都在事实块逐字在场。"""
    app, _capture = _build(tmp_path)
    try:
        (tmp_path / "ws" / "poem.md").write_text("《读李义山集》沧海月明珠有泪。\n", encoding="utf-8")
        (tmp_path / "ws" / "quote.md").write_text("最新价 16.97 元。\n", encoding="utf-8")
        outcome = app.session.handle_turn("读一下 poem.md 把诗给我，再读 quote.md 告诉我最新价")
        assert outcome.status == "answered", f"status={outcome.status}: {outcome.text}"

        delivery = _delivery_of(_last_delivered(app))
        facts = delivery.get("facts") or ""
        assert "沧海月明珠有泪" in facts, "诗没有在事实块里"
        assert "16.97" in facts, "行情数字不在事实块里"
        assert delivery.get("artifact_id"), "advice.delivered 缺 artifact_id"
        _log(f"[facts] {facts[:200]}")
    finally:
        app.close()
        shutil.rmtree(tmp_path, ignore_errors=True)


def test_e2e_multi_turn_reread_same_topic(tmp_path) -> None:
    """场景 3（多轮同话题）：turn1 报告数字；turn2 重读并解读——数字在本轮证据合法在场。"""
    app, _capture = _build(tmp_path)
    try:
        (tmp_path / "ws" / "data.md").write_text("产品 A：月利润 16000 元，环比增长 12%。\n", encoding="utf-8")
        first = app.session.handle_turn("读一下 data.md，报告产品的月利润")
        assert first.status == "answered", f"turn1 前置失败：{first.status}"
        assert "16000" in (first.text or ""), "turn1 没有读到利润数字（前置失败）"

        second = app.session.handle_turn("再读一遍 data.md，结合数据说说有什么经营风险")
        assert second.status == "answered", f"turn2 前置失败：{second.status}"
        delivery = _delivery_of(_last_delivered(app))
        assert "16000" in (delivery.get("facts") or ""), "turn2 没有重新取到数据（事实块缺数字）"
        _log("[multi-turn reread] 数字在本轮事实块合法在场")
    finally:
        app.close()
        shutil.rmtree(tmp_path, ignore_errors=True)


def test_e2e_summarize_numbers_stay_in_facts(tmp_path) -> None:
    """场景 4：总结任务——数字在事实块/证据里逐字在场，解读交付有效即可。

    历史注记：本场景原断言"手写数字降档 unverified + 免责注"（D-057/D-058），
    该机制随 thin-delivery 退役（D-060：解读不贴档位、不做数字对账）。
    """
    app, _capture = _build(tmp_path)
    try:
        (tmp_path / "ws" / "data.md").write_text(
            "产品 A：月利润 16000 元，环比增长 12%，退货率 3%。\n", encoding="utf-8"
        )
        outcome = app.session.handle_turn("读一下 data.md，给我总结三个要点")
        assert outcome.status == "answered", f"status={outcome.status}: {outcome.text}"

        delivery = _delivery_of(_last_delivered(app))
        assert (delivery.get("facts") or "").strip(), "事实块为空"
        assert "16000" in (delivery.get("facts") or ""), "数字不在事实块里"
        # 解读可为空（模型不可用/空草稿走 fallback），但整包交付必须有效
        assert (outcome.text or "").strip(), "交付为空"
        _log("[summarize] 数字在事实块在场，交付有效")
    finally:
        app.close()
        shutil.rmtree(tmp_path, ignore_errors=True)


def test_e2e_cancel_gated_run(tmp_path) -> None:
    """场景 5（D-028 e2e 首验）：gated 步等待审批时取消 → 判定如实说取消。"""
    app, _capture = _build(tmp_path)
    try:
        outcome = app.session.handle_turn("创建一个 greeting.txt 文件，内容写 Hello World")
        if outcome.status != "waiting_human":
            # 真实 planner 未对该步设闸：跳过（显式 skip 说明，不静默）
            pytest.skip(f"真实 planner 未对 fs.write 设闸（status={outcome.status}），取消场景无法触发")
        run_id = outcome.run_id
        assert run_id, "挂起但没有 run_id"

        cancelled = app.session.cancel_run(run_id, "用户取消")
        assert cancelled.status == "answered", f"取消失败：{cancelled.status}"

        cancelled_events = _events_of(app, "run.cancelled")
        assert cancelled_events, "没有 run.cancelled 事件（D-028 边界取消）"
        assert "取消" in (cancelled.text or ""), "取消通知不在场"
        assert not _events_of(app, "run.completed"), "取消后不应出现 run.completed"
    finally:
        app.close()
        shutil.rmtree(tmp_path, ignore_errors=True)
