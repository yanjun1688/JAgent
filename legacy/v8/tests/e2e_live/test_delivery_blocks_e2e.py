"""thin-delivery（D-060/D-061/D-062）真实 LLM E2E：五条多步骤/多轮场景。

    pytest tests/e2e_live/test_delivery_blocks_e2e.py -m llm -s

每条场景断言**现行结构性契约**（事实块/解读/交付字段），不断言模型的具体措辞
（真实模型输出不可逐字预测）。历史注记：本文件原为 D-058/D-059 分格交付
（blocks/claims/regime），那套契约已随 thin-delivery 退役（D-084⑨ 再基线）：

1. artifact_delivery——读诗任务：诗原文逐字在场（事实块）+ advice.delivered 带 artifact_id；
2. verdict_line——执行任务：事实块含系统模板的步数结论（代码写，非模型手写）；
3. gather_two_files——两步取数 + 判断：facts 含关键数字、interpretation 在场；
4. failed_run_honesty——读不存在的文件：run.failed 如实落盘，事实块带错误码，无"已修复"谎报；
5. cross_topic_no_contamination——先茅台后兖矿：第二轮交付不携带第一轮数据。
"""

from __future__ import annotations

import json
import shutil
import sys
import time
from pathlib import Path
from typing import Any

import pytest

from jagent.agent.model import from_env
from jagent.api.__main__ import _load_dotenv
from jagent.contracts import Budget
from jagent.wiring import BuildOptions, build_app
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


def _delivery_of(payload: dict) -> dict:
    return payload.get("delivery") or {}


def _last_delivered(app) -> dict:
    delivered = [e.payload for e in app.store.read() if e.type.value == "advice.delivered"]
    assert delivered, "没有 advice.delivered 事件"
    return delivered[-1]


def _events_of(app, type_value: str) -> list:
    return [e for e in app.store.read() if e.type.value == type_value]


POEM = "《读李义山集》\n沧海月明珠有泪，蓝田日暖玉生烟。\n此情可待成追忆，只是当时已惘然。\n"


def test_e2e_artifact_delivery_reads_poem_verbatim(tmp_path) -> None:
    """场景 1（多步）：读诗 + 总结亮点 → 诗原文逐字在场（事实块）+ 交付带 artifact_id。"""
    app, _ = _build(tmp_path)
    started = time.perf_counter()
    try:
        (tmp_path / "ws" / "poem.md").write_text(POEM, encoding="utf-8")
        (tmp_path / "ws" / "notes.md").write_text("备注：此诗为李商隐怀旧名篇。\n", encoding="utf-8")
        _log("=" * 72)
        outcome = app.session.handle_turn("读一下 poem.md 和 notes.md，把诗原文完整给我，并说说这首诗的情感基调")
        _log(f"[状态] {outcome.status} · [耗时] {time.perf_counter() - started:.1f}s")

        assert outcome.status == "answered", f"status={outcome.status}: {outcome.text}"
        payload = _last_delivered(app)
        delivery = _delivery_of(payload)

        # 结构性契约：交付三件套齐备（facts 代码写 / interpretation 模型写 / fallback 如实）
        assert delivery.get("facts"), "事实块缺失"
        assert delivery.get("artifact_id"), "advice.delivered 缺 artifact_id（D-029 全文落产物库）"
        # 诗原文逐字在场：事实块从读回观测渲染，不是模型复述
        assert "沧海月明珠有泪" in (delivery.get("facts") or ""), "诗原文没有逐字出现在事实块里"
        _log(f"[facts] {(delivery.get('facts') or '')[:200]}")
    finally:
        app.close()
        shutil.rmtree(tmp_path, ignore_errors=True)


def test_e2e_verdict_line_is_system_rendered(tmp_path) -> None:
    """场景 2：执行任务 → 事实块含系统模板的步数结论（D-062：run.completed 只表示执行完成）。"""
    app, _ = _build(tmp_path)
    try:
        (tmp_path / "ws" / "quote.txt").write_text("last_price=17.19\n", encoding="utf-8")
        outcome = app.session.handle_turn("读一下 quote.txt，告诉我里面的最新价")
        assert outcome.status == "answered", f"status={outcome.status}: {outcome.text}"

        payload = _last_delivered(app)
        facts = _delivery_of(payload).get("facts") or ""
        # 判定行来自系统模板（代码渲染，模型手写判定不进来）
        assert "步通过" in facts, f"事实块缺步数结论：{facts[:200]!r}"
        assert "17.19" in facts, "读到的行情数字不在事实块里"
        _log(f"[facts] {facts[:200]}")
    finally:
        app.close()
        shutil.rmtree(tmp_path, ignore_errors=True)


def test_e2e_gather_two_files_facts_and_interpretation(tmp_path) -> None:
    """场景 3（多步）：两步取数 + 判断 → facts 含关键数字，interpretation 在场。"""
    app, _ = _build(tmp_path)
    try:
        (tmp_path / "ws" / "data.md").write_text(
            "产品 A：当前单价 100 元，月销量 400 件，单位成本 60 元，月利润 16000 元。\n"
            "产品 B：当前单价 80 元，月销量 200 件，单位成本 55 元，月利润 5000 元。\n",
            encoding="utf-8",
        )
        (tmp_path / "ws" / "notes.md").write_text("背景：产品 A 是主力产品，B 是试水产品。\n", encoding="utf-8")
        outcome = app.session.handle_turn("读一下 data.md 和 notes.md，对比两个产品的盈利情况，哪个更值得加大投入？")
        assert outcome.status == "answered", f"status={outcome.status}: {outcome.text}"

        payload = _last_delivered(app)
        delivery = _delivery_of(payload)
        assert delivery.get("facts") and delivery.get("interpretation"), "交付缺事实块或解读"
        for marker in ("16000", "5000"):
            assert marker in (delivery.get("facts") or ""), f"取数数字 {marker} 不在事实块里"
        # run 真的跑完了且至少两步取数
        steps = [
            step
            for event in _events_of(app, "plan.proposed")
            for step in (event.payload.get("plan") or {}).get("steps", [])
        ]
        assert len(steps) >= 2, f"计划少于两步：{len(steps)}"
        assert _events_of(app, "run.completed"), "run 没有完成"
        _log(f"[facts] {(delivery.get('facts') or '')[:200]}")
    finally:
        app.close()
        shutil.rmtree(tmp_path, ignore_errors=True)


def test_e2e_failed_run_states_failure_honestly(tmp_path) -> None:
    """场景 4：读不存在的文件 → run.failed 如实落盘、事实块带错误码、无"已修复"谎报。"""
    app, _ = _build(tmp_path)
    try:
        outcome = app.session.handle_turn("读一下 no_such_file_42.md 里面的内容")
        assert outcome.status == "answered", f"status={outcome.status}"

        payload = _last_delivered(app)
        delivery = _delivery_of(payload)
        text = outcome.text or ""
        assert _events_of(app, "run.failed"), "run 没有失败（前置失败）"
        facts = delivery.get("facts") or ""
        assert "not_found" in facts or "失败" in facts, f"事实块没有如实呈现失败：{facts[:200]!r}"
        # 谎报防线：交付全文不出现"已修复"（失败就是失败，D-026 口径）
        assert "已修复" not in text, "交付谎报已修复"
        _log(f"[facts] {facts[:200]}")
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

        # 跨话题污染检查（D-058 槽位生命周期）：**turn2 的**建议合成不得携带 turn1
        # 数据。turn1 自己的 propose prompt 带自己任务的数据天经地义，不检查。
        # 若 turn2 重读了 maotai.md，则该数据是本轮新证据（合法在场），泄漏通道不适用。
        prompts_before_turn2 = len(capture.propose_prompts)
        second = app.session.handle_turn("读一下 yangkuang.md，告诉我兖矿的现价")
        assert second.status == "answered", f"turn2 前置失败：{second.status}"
        second_text = second.text or ""
        assert "16.97" in second_text, "turn2 没有读到兖矿价格"

        turn2_plans = [
            (event.payload.get("plan") or {}).get("steps", []) for event in _events_of(app, "plan.proposed")[1:]
        ]
        reread_maotai = any(
            "maotai" in json.dumps(step.get("args", {}), ensure_ascii=False) for steps in turn2_plans for step in steps
        )
        if not reread_maotai:
            assert "1999.99" not in second_text, "turn2 交付泄漏了 turn1 的茅台数据"
            for prompt in capture.propose_prompts[prompts_before_turn2:]:
                assert "1999.99" not in prompt, "建议提示词泄漏了 turn1 的茅台数据（陈旧槽位）"
            _log(f"[propose prompts] turn2 共 {len(capture.propose_prompts) - prompts_before_turn2} 次，均无跨话题泄漏")
        else:
            _log("[合法重读] turn2 计划重读了 maotai.md——数据是本轮新证据，泄漏通道不适用")
    finally:
        app.close()
        shutil.rmtree(tmp_path, ignore_errors=True)
