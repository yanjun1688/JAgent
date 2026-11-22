"""分格交付（D-058/D-059）真实 LLM E2E：第二组五条不同场景。

    pytest tests/e2e_live/test_blocks_scenarios_e2e.py -m llm -s

与第一组（test_delivery_blocks_e2e）互补的新场景：

1. compare_two_files——双文件对比（多步 gather + E19 建议）；
2. artifact_plus_numbers——制品本体 + 数字混合交付（格子1 与格子4 并存）；
3. multi_turn_reread——多轮同话题重新取数解读（数字在本轮证据合法在场）；
4. handwritten_numbers_downgraded——真实模型手写数字 → 降档 unverified 首验；
5. cancel_gated_run——边界取消（D-028 e2e 首验：在跑步跑完、未开步不开）。

断言全部为**结构性契约**（分格/claims/regime/事件），对模型措辞保持宽容；
对依赖模型行为的分支（如是否设闸）用显式 skip 说明，不静默。
"""

from __future__ import annotations

import shutil
import sys
import time

import pytest

from tests.e2e_live.test_delivery_blocks_e2e import (
    _blocks_of,
    _build,
    _claims_of,
    _last_delivered,
)

pytestmark = pytest.mark.llm


def _log(message: str = "") -> None:
    print(message, file=sys.__stdout__, flush=True)


def test_e2e_compare_two_files_gather(tmp_path) -> None:
    """场景 1（多步 gather）：双文件对比 → ≥2 步取数 + 建议交付 + claims 机读。"""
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

        plans = [
            (event.payload.get("plan") or {}).get("steps", [])
            for event in app.store.read()
            if event.type.value == "plan.proposed"
        ]
        flat = [s for steps in plans for s in steps]
        assert len(plans) >= 1 and len(flat) >= 2, f"计划步数不足：{len(flat)}"

        payload = _last_delivered(app)
        delivery = payload.get("delivery") or {}
        claims = _claims_of(payload)
        assert claims, "建议没有任何机读 claims"
        assert delivery.get("regime") in ("grounded", "unverified"), f"regime={delivery.get('regime')}"
        # 两个产品的关键数字都应在场（槽位渲染或系统判定格）
        for marker in ("400", "200"):
            assert marker in (outcome.text or ""), f"取数数字 {marker} 不在交付里"
        _log(f"[claims] {len(claims)} 条")
    finally:
        app.close()
        shutil.rmtree(tmp_path, ignore_errors=True)


def test_e2e_artifact_plus_numbers_mixed_delivery(tmp_path) -> None:
    """场景 2：诗（制品本体）+ 行情（数字）混合交付——格子1 与格子4 并存。"""
    app, _capture = _build(tmp_path)
    try:
        (tmp_path / "ws" / "poem.md").write_text("《读李义山集》沧海月明珠有泪。\n", encoding="utf-8")
        (tmp_path / "ws" / "quote.md").write_text("最新价 16.97 元。\n", encoding="utf-8")
        outcome = app.session.handle_turn("读一下 poem.md 把诗给我，再读 quote.md 告诉我最新价")
        assert outcome.status == "answered", f"status={outcome.status}: {outcome.text}"

        payload = _last_delivered(app)
        artifact_claims = [c for c in _claims_of(payload) if c.get("kind") == "artifact"]
        assert "沧海月明珠有泪" in (outcome.text or ""), "诗没有在场"
        assert "16.97" in (outcome.text or ""), "行情数字不在场"
        if artifact_claims:
            # 模型用了制品槽位：断言哈希与机读结构
            assert artifact_claims[0].get("sha256"), "制品 claim 缺哈希"
            assert "artifact" in [b.get("kind") for b in _blocks_of(payload)], "制品块缺失"
        else:
            # 模型槽位依从率波动（真实模型首验记录）：散文复述在场但无逐字保证
            _log("[依从率] 本轮模型未用制品槽位（散文复述）——槽位依从率样本 +1")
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
        assert "16000" in (second.text or ""), "turn2 没有重新取到数据"

        payload = _last_delivered(app)
        claims = _claims_of(payload)
        citations = (payload.get("evidence") or {}).get("citations") or []
        assert claims or citations, "turn2 建议既无 claims 也无 citations（机读信号缺失）"
    finally:
        app.close()
        shutil.rmtree(tmp_path, ignore_errors=True)


def test_e2e_handwritten_numbers_downgraded_to_unverified(tmp_path) -> None:
    """场景 4（真实模型手写数字降档首验）：总结里的数字若为手写 → unverified + 免责注。"""
    app, _capture = _build(tmp_path)
    try:
        (tmp_path / "ws" / "data.md").write_text(
            "产品 A：月利润 16000 元，环比增长 12%，退货率 3%。\n", encoding="utf-8"
        )
        outcome = app.session.handle_turn("读一下 data.md，给我总结三个要点")
        assert outcome.status == "answered", f"status={outcome.status}: {outcome.text}"

        payload = _last_delivered(app)
        delivery = payload.get("delivery") or {}
        regime = delivery.get("regime")
        assert regime in ("grounded", "unverified"), f"regime={regime}"
        # 模型可合法选择不含数字的定性解读（数字留在证据/工件里）——交付本身有效即可
        assert (outcome.text or "").strip(), "解读交付为空"

        if regime == "unverified":
            # 诚实软失败：降档必须带免责注（手写数字清单）
            assert "未经核对" in (outcome.text or ""), "unverified 交付缺免责注"
            prose_claims = [c for c in _claims_of(payload) if c.get("kind") == "prose_number"]
            assert prose_claims, "unverified 但没有手写数字登记（claims 缺失）"
            _log(f"[降档] regime=unverified，手写数字 {len(prose_claims)} 个已登记")
        else:
            _log("[全槽位] 模型完全槽位化，regime=grounded（依从率样本 +1）")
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

        cancelled_events = [e for e in app.store.read() if e.type.value == "run.cancelled"]
        assert cancelled_events, "没有 run.cancelled 事件（D-028 边界取消）"
        assert "取消" in (cancelled.text or ""), "取消通知不在场"
        completed = [e for e in app.store.read() if e.type.value == "run.completed"]
        assert not completed, "取消后不应出现 run.completed"
    finally:
        app.close()
        shutil.rmtree(tmp_path, ignore_errors=True)
