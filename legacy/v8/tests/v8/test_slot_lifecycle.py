"""槽位生命周期（D-058）：跨话题的陈旧槽位不再注入建议提示词。

污染现场（run_25b02e85158b，2026-11-21）：上一个话题（贵州茅台 600519）的
槽位残留在会话状态里，被模型抄进兖矿能源的建议正文（gate 事后拦下，D-057
软标注兜住了投递，但源头在槽位生命周期）。

修复：建议合成（Propose）只看**本轮对话链活跃**的槽位——最近一次
非 needs_input 的 TURN_ENDED 之后的 slot.updated。追问也会落 TURN_ENDED，
但它不是对话链边界，clarify 链内的槽位因此保持活跃；澄清计数周期另有谓词
（只有真正交付才重置）。路由/规划仍看全量槽位。

场景（BDD）：
- Given turn1 澄清问 slot q、turn2 用户答"600519 贵州茅台"并完成 answered run，
- When turn3 换话题（兖矿能源 gather），
- Then 建议提示词里不再出现 600519/贵州茅台（陈旧槽位已过链边界）。
- 正例：clarify 链内的槽位（本轮刚回答）照常注入。
"""

from __future__ import annotations

import json
from pathlib import Path

from jagent.contracts import (
    ClarifyDraft,
    IntentDecision,
    IntentType,
    Plan,
    Question,
    Step,
)
from jagent.wiring import BuildOptions, build_app

ADVICE_600188 = {
    "info": ["标的确认：兖矿能源（600188.SH）"],
    "risks": ["煤价波动风险"],
    "framework": ["先核对仓位成本，再决定补仓节奏。"],
    "refs": [{"step_id": "read", "field": "content", "label": "兖矿行情"}],
    "sources": [],
    "body": "兖矿能源现状如引用所示。",
}


class _SeqRouter:
    """按顺序返回意图的路由桩：clarify→execute→gather 的多轮链。"""

    def __init__(self, intents: list[IntentType]) -> None:
        self._intents = list(intents)

    def route(self, **kwargs: object) -> IntentDecision:
        intent = self._intents.pop(0) if self._intents else IntentType.EXECUTE
        return IntentDecision(type=intent, confidence=0.9, reason="seq_router")


class _CapturingModel:
    """四路桩：捕获 propose prompt（槽位注入面），按系统提示词锚点分派。"""

    def __init__(self, propose_replies: list[str], reporter_replies: list[str]) -> None:
        self._propose_replies = list(propose_replies)
        self._reporter_replies = list(reporter_replies)
        self.propose_prompts: list[str] = []

    def complete(self, *, system: str = "", prompt: str = "", temperature: float = 0.0):
        from jagent.ports import ModelReply

        if "建议合成器" in system:
            self.propose_prompts.append(prompt)
            reply = self._propose_replies.pop(0) if self._propose_replies else "{}"
            return ModelReply(text=reply)
        if "收尾总结者" in system:
            reply = self._reporter_replies.pop(0) if self._reporter_replies else "读取完成。"
            return ModelReply(text=reply)
        raise AssertionError(f"unexpected model call: {system[:40]}")


def _read_plan(path: str) -> Plan:
    return Plan(
        steps=(Step(id="read", tool="fs.read", args={"path": path}, verify=None),),
        then="advice",
    )


def _write(path: Path, name: str, content: str) -> None:
    (path / "ws" / name).write_text(content, encoding="utf-8")


def test_stale_slot_from_previous_topic_does_not_reach_the_advice_prompt(tmp_path) -> None:
    model = _CapturingModel(
        propose_replies=[json.dumps(ADVICE_600188, ensure_ascii=False)],
        reporter_replies=["读取完成。"],
    )
    app = build_app(
        tmp_path,
        options=BuildOptions(
            planner=__import__("tests.support", fromlist=["DraftPlanner"]).DraftPlanner(
                [
                    ClarifyDraft(questions=(Question(slot="q", text="要看哪只？"),)),
                    _read_plan("600519.md"),
                    _read_plan("600188.md"),
                ]
            ),
            router=_SeqRouter([IntentType.EXECUTE, IntentType.EXECUTE, IntentType.GATHER]),
            model=model,
        ),
    )
    _write(app.root, "600519.md", "茅台行情")
    _write(app.root, "600188.md", "兖矿行情")

    # turn1：澄清问 q（needs_input，不落 TURN_ENDED）
    first = app.session.handle_turn("帮我看一只股票")
    assert first.status == "needs_input", f"前置失败：{first.status}"
    # turn2：回答 q=600519 贵州茅台 → slot.updated → execute run → answered（链边界后移）
    second = app.session.handle_turn("600519 贵州茅台", {"q": "600519 贵州茅台"})
    assert second.status == "answered", f"前置失败：{second.status}"
    slot_events = [e for e in app.store.read() if e.type.value == "slot.updated"]
    assert slot_events and slot_events[-1].payload["value"] == "600519 贵州茅台", "前置失败：槽位没写进账本"

    # turn3：换话题（兖矿能源 gather）——陈旧槽位不得注入建议提示词
    third = app.session.handle_turn("查一下兖矿能源的现价和财务数据，判断能否补仓")
    assert third.status == "answered", f"前置失败：{third.status}"
    assert model.propose_prompts, "gather 应调用建议合成"
    prompt = model.propose_prompts[-1]
    assert "600519" not in prompt, "陈旧槽位（贵州茅台 600519）泄漏进了建议提示词"
    assert "贵州茅台" not in prompt
    assert "兖矿行情" in prompt, "本轮证据应正常在场"
    app.close()


def test_slot_answered_within_the_clarify_chain_stays_active(tmp_path) -> None:
    """正例：clarify 链内回答的槽位（本轮刚写）照常注入建议提示词。"""

    model = _CapturingModel(
        propose_replies=[json.dumps(ADVICE_600188, ensure_ascii=False)],
        reporter_replies=["读取完成。"],
    )
    app = build_app(
        tmp_path,
        options=BuildOptions(
            planner=__import__("tests.support", fromlist=["DraftPlanner"]).DraftPlanner(
                [
                    ClarifyDraft(questions=(Question(slot="q", text="要看哪只？"),)),
                    _read_plan("600519.md"),
                ]
            ),
            router=_SeqRouter([IntentType.EXECUTE, IntentType.GATHER]),
            model=model,
        ),
    )
    _write(app.root, "600519.md", "茅台行情")

    first = app.session.handle_turn("帮我看一只股票")
    assert first.status == "needs_input", f"前置失败：{first.status}"
    second = app.session.handle_turn("600519 贵州茅台", {"q": "600519 贵州茅台"})
    assert second.status == "answered", f"前置失败：{second.status}"

    assert model.propose_prompts, "gather 应调用建议合成"
    prompt = model.propose_prompts[-1]
    assert "600519" in prompt, "clarify 链内的活跃槽位应照常注入"
    app.close()


def test_all_slots_from_a_multi_round_clarify_chain_stay_active(tmp_path) -> None:
    """Given 两轮 clarify 各回答一个槽位，When 第三轮 gather 合成建议，
    Then 两个槽位都还在活跃集里——追问的 needs_input 不是对话链边界。"""

    model = _CapturingModel(
        propose_replies=[json.dumps(ADVICE_600188, ensure_ascii=False)],
        reporter_replies=["读取完成。"],
    )
    app = build_app(
        tmp_path,
        options=BuildOptions(
            planner=__import__("tests.support", fromlist=["DraftPlanner"]).DraftPlanner(
                [
                    ClarifyDraft(questions=(Question(slot="q1", text="看哪只股票？"),)),
                    ClarifyDraft(questions=(Question(slot="q2", text="看哪个维度？"),)),
                    _read_plan("600188.md"),
                ]
            ),
            router=_SeqRouter([IntentType.EXECUTE, IntentType.EXECUTE, IntentType.GATHER]),
            model=model,
        ),
    )
    _write(app.root, "600188.md", "兖矿行情")

    first = app.session.handle_turn("帮我看一只股票")
    assert first.status == "needs_input", f"前置失败：{first.status}"
    second = app.session.handle_turn("贵州茅台", {"q1": "贵州茅台 600519"})
    assert second.status == "needs_input", f"前置失败：{second.status}"
    third = app.session.handle_turn("看财务数据", {"q2": "财务数据 600188"})
    assert third.status == "answered", f"前置失败：{third.status}"

    assert model.propose_prompts, "gather 应调用建议合成"
    prompt = model.propose_prompts[-1]
    assert "贵州茅台" in prompt, "第一轮回答的槽位被 needs_input 误判成链边界"
    assert "财务数据" in prompt, "最后一轮回答的槽位应照常在场"
    app.close()
