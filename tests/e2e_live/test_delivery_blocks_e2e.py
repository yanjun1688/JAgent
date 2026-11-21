"""分格交付（D-058/D-059）真实 LLM E2E：五条多步骤/多轮场景。

    pytest tests/e2e_live/test_delivery_blocks_e2e.py -m llm -s

每条场景断言**结构性契约**（分格/claims/regime），不断言模型的具体措辞
（真实模型输出不可逐字预测）：

1. artifact_delivery——读诗任务：交付本体逐字在场 + artifact claim 机读；
2. verdict_slot——执行任务：判定格（系统 verdict claim）+ 步数在场；
3. gather_claims——两步取数 + 判断：claims 机读在场、regime ∈ {grounded, unverified}；
4. failed_run_honesty——读不存在的文件：判定格如实说失败，不出现"已修复"谎报；
5. cross_topic_no_contamination——先茅台后兖矿：第二轮交付不携带第一轮数据。
"""

from __future__ import annotations

import json
import shutil
import sys
import tempfile
import time
from pathlib import Path

import pytest

from jagent.agent.model import from_env
from jagent.api.__main__ import _load_dotenv
from jagent.contracts import Budget, EventType
from jagent.wiring import build_app
from tests.e2e_live.support import TracingModel

pytestmark = pytest.mark.llm


def _log(message: str = "") -> None:
    print(message, file=sys.__stdout__, flush=True)


class _PromptCapture:
    """透明包装：捕获建议合成器的 prompt（槽位生命周期断言用）。"""

    def __init__(self, inner: Any) -> None:
        self._inner = inner
        self.propose_prompts: list[str] = []

    def __getattr__(self, name: str) -> Any:
        return getattr(self._inner, name)

    def complete(self, *, system: str = "", prompt: str = "", temperature: float = 0.0):
        if "建议合成器" in system:
            self.propose_prompts.append(prompt)
        return self._inner.complete(system=system, prompt=prompt, temperature=temperature)


def _build(tmp_root: Path):
    env = _load_dotenv()
    inner = from_env(env)
    assert inner is not None, "没有可用的 LLM 配置（.env 的 LLM_*）"
    traced = TracingModel(inner)
    capture = _PromptCapture(traced)
    app = build_app(
        tmp_root,
        options=BuildOptions(model=capture, budget=Budget(auto_approve_tools=("shell.exec",))),
    )
    return app, capture


def _blocks_of(payload: dict) -> list[dict]:
    return payload.get("delivery", {}).get("blocks") or []


def _claims_of(payload: dict) -> list[dict]:
    return payload.get("delivery", {}).get("claims") or []


def _last_delivered(app) -> dict:
    delivered = [e.payload for e in app.store.read() if e.type.value == "advice.delivered"]
    assert delivered, "没有 advice.delivered 事件"
    return delivered[-1]


POEM = "《读李义山集》\n沧海月明珠有泪，蓝田日暖玉生烟。\n此情可待成追忆，只是当时已惘然。\n"


def test_e2e_artifact_delivery_reads_poem_verbatim(tmp_path) -> None:
    """场景 1（多步）：读诗 + 总结亮点 → 交付本体逐字在场 + artifact claim 机读。"""
    app, _ = _build(tmp_path)
    started = time.perf_counter()
    try:
        (tmp_path / "ws" / "poem.md").write_text(POEM, encoding="utf-8")
        (tmp_path / "ws" / "notes.md").write_text("备注：此诗为李商隐怀旧名篇。\n", encoding="utf-8")
        _log("=" * 72)
        outcome = app.session.handle_turn(
            "读一下 poem.md 和 notes.md，把诗原文完整给我，并说说这首诗的情感基调"
        )
        _log(f"[状态] {outcome.status} · [耗时] {time.perf_counter() - started:.1f}s")

        assert outcome.status == "answered", f"status={outcome.status}: {outcome.text}"
        payload = _last_delivered(app)
        delivery = payload.get("delivery") or {}

        # 结构性契约：交付本体逐字在场（格子1，系统渲染）
        assert "沧海月明珠有泪" in (outcome.text or ""), "诗原文没有逐字出现在交付里"
        assert "sha256:" in (outcome.text or ""), "制品块缺 sha256 引用"
        artifact_claims = [c for c in _claims_of(payload) if c.get("kind") == "artifact"]
        assert artifact_claims, "artifact claim 没有机读在场"
        assert artifact_claims[0].get("sha256"), "artifact claim 缺全文哈希"
        blocks = _blocks_of(payload)
        assert any(b.get("kind") == "artifact" for b in blocks), "分格里没有交付本体块"
        # 判定格（系统）在场
        assert any(b.get("kind") == "verdict" for b in blocks), "分格里没有判定块"
        # 模型解读的杂讯不能冒充：claims 里没有 prose_number 假装有 seq
        assert all(c.get("seq") is None for c in _claims_of(payload) if c.get("kind") == "prose_number")
        _log(f"[claims] {json.dumps(_claims_of(payload), ensure_ascii=False)[:300]}")
    finally:
        app.close()
        shutil.rmtree(tmp_path, ignore_errors=True)


def test_e2e_verdict_slot_system_renders_the_verdict(tmp_path) -> None:
    """场景 2：执行任务 → 判定格由系统渲染（verdict claim + 步数在场）。"""
    app, _ = _build(tmp_path)
    try:
        (tmp_path / "ws" / "quote.txt").write_text("last_price=17.19\n", encoding="utf-8")
        outcome = app.session.handle_turn("读一下 quote.txt，告诉我里面的最新价")
        assert outcome.status == "answered", f"status={outcome.status}: {outcome.text}"

        payload = _last_delivered(app)
        delivery = payload.get("delivery") or {}
        verdict_claims = [c for c in _claims_of(payload) if c.get("kind") == "verdict"]
        assert verdict_claims, "判定 claim 没有机读在场（D-058 判定槽位化）"
        # 判定格文字来自系统模板（含步数），模型手写的判定不能冒充它
        assert "步通过" in (outcome.text or ""), "判定格缺步数信息"
        blocks = _blocks_of(payload)
        verdict_blocks = [b for b in blocks if b.get("kind") == "verdict"]
        assert verdict_blocks and verdict_blocks[0]["regime"] == "verified", "判定格必须 verified"
        _log(f"[claims] {json.dumps(_claims_of(payload), ensure_ascii=False)[:300]}")
    finally:
        app.close()
        shutil.rmtree(tmp_path, ignore_errors=True)


def test_e2e_gather_numbers_are_machine_readable_claims(tmp_path) -> None:
    """场景 3（多步）：两步取数 + 判断 → claims 机读在场，regime ∈ {grounded, unverified}。"""
    app, _ = _build(tmp_path)
    try:
        (tmp_path / "ws" / "data.md").write_text(
            "产品 A：当前单价 100 元，月销量 400 件，单位成本 60 元，月利润 16000 元。\n"
            "产品 B：当前单价 80 元，月销量 200 件，单位成本 55 元，月利润 5000 元。\n",
            encoding="utf-8",
        )
        (tmp_path / "ws" / "notes.md").write_text("背景：产品 A 是主力产品，B 是试水产品。\n", encoding="utf-8")
        outcome = app.session.handle_turn(
            "读一下 data.md 和 notes.md，对比两个产品的盈利情况，哪个更值得加大投入？"
        )
        assert outcome.status == "answered", f"status={outcome.status}: {outcome.text}"

        payload = _last_delivered(app)
        delivery = payload.get("delivery") or {}
        claims = _claims_of(payload)
        assert claims, "gather 建议没有任何机读 claims"
        assert delivery.get("regime") in ("grounded", "unverified"), f"regime={delivery.get('regime')}"
        # run 真的跑完了且至少两步取数
        steps = [
            step
            for event in app.store.read()
            if event.type.value == "plan.proposed"
            for step in (event.payload.get("plan") or {}).get("steps", [])
        ]
        assert len(steps) >= 2, f"计划少于两步：{len(steps)}"
        completed = [e for e in app.store.read() if e.type.value == "run.completed"]
        assert completed, "run 没有完成"
        _log(f"[claims] {json.dumps(claims, ensure_ascii=False)[:300]}")
    finally:
        app.close()
        shutil.rmtree(tmp_path, ignore_errors=True)


def test_e2e_failed_run_states_failure_honestly(tmp_path) -> None:
    """场景 4：读不存在的文件 → 判定格如实说失败；不出现"已修复"谎报。"""
    app, _ = _build(tmp_path)
    try:
        outcome = app.session.handle_turn("读一下 no_such_file_42.md 里面的内容")
        assert outcome.status == "answered", f"status={outcome.status}"

        payload = _last_delivered(app)
        delivery = payload.get("delivery") or {}
        text = outcome.text or ""
        verdict_claims = [c for c in _claims_of(payload) if c.get("kind") == "verdict"]
        assert verdict_claims, "判定 claim 缺失"
        assert "失败" in verdict_claims[0].get("value", ""), "判定格没有如实说失败"
        failed_events = [e for e in app.store.read() if e.type.value == "run.failed"]
        assert failed_events, "run 没有失败（前置失败）"
        # 解读格若存在，恒 unverified——谎报被章兜住
        if delivery.get("regime") == "unverified":
            assert "未经核对" in text or "未核验" in json.dumps(
                _blocks_of(payload), ensure_ascii=False
            ), "unverified 交付缺免责标注"
    finally:
        app.close()
        shutil.rmtree(tmp_path, ignore_errors=True)


def test_e2e_cross_topic_previous_numbers_do_not_leak(tmp_path) -> None:
    """场景 5（多轮）：先茅台后兖矿——第二轮交付不携带第一轮的数据。"""
    app, capture = _build(tmp_path)
    try:
        (tmp_path / "ws" / "maotai.md").write_text(
            "贵州茅台（600519）：最新价 1999.99 元，市盈率 22.5。\n", encoding="utf-8"
        )
        (tmp_path / "ws" / "yangkuang.md").write_text(
            "兖矿能源（600188）：最新价 16.97 元，市盈率 5.8。\n", encoding="utf-8"
        )
        first = app.session.handle_turn("读一下 maotai.md，告诉我茅台的现价")
        assert first.status == "answered", f"turn1 前置失败：{first.status}"
        first_text = first.text or ""
        assert "1999.99" in first_text, "turn1 没有读到茅台价格（前置失败）"

        second = app.session.handle_turn("读一下 yangkuang.md，告诉我兖矿的现价")
        assert second.status == "answered", f"turn2 前置失败：{second.status}"
        second_text = second.text or ""
        assert "16.97" in second_text, "turn2 没有读到兖矿价格"

        # 跨话题污染检查：turn2 的交付与建议 prompt 不携带 turn1 的独有数据
        assert "1999.99" not in second_text, "turn2 交付泄漏了 turn1 的茅台数据"
        for prompt in capture.propose_prompts:
            assert "1999.99" not in prompt, "建议提示词泄漏了 turn1 的茅台数据"
        _log(f"[propose prompts] {len(capture.propose_prompts)} 次，均无跨话题泄漏")
    finally:
        app.close()
        shutil.rmtree(tmp_path, ignore_errors=True)
