"""七层验证链路日志（D-059）：一次 gather 轮，jagent.chain 日志按序给出完整故事线。

用户要求（2026-11-21）："验证的整个流程七个层级关键信息都要打上日志，到时候
直接日志一看就明白了。" 每层一行关键事实：

L1 route → L2 plan frozen/rejected → L3 step/verify（已有）→ L4 run 终态（已有）
→ L5 delivery（已有）→ L6 gate + advice outcome → L7 evidence bundle + slots active。
"""

from __future__ import annotations

import json
import logging
from pathlib import Path

from jagent.contracts import (
    ClarifyDraft,
    IntentDecision,
    IntentType,
    Plan,
    Question,
    Step,
    Verify,
    EvidenceReq,
)
from jagent.wiring import BuildOptions, build_app
from tests.support import DraftPlanner, FixedRouter

ADVICE = {
    "info": ["数据已取到"],
    "risks": ["数据可能滞后"],
    "framework": ["先核对口径。"],
    "refs": [{"step_id": "read", "field": "content", "label": "文件数据"}],
    "sources": [],
    "body": "文件数据如引用所示。",
}


class _SeqRouter:
    def __init__(self, intents: list[IntentType]) -> None:
        self._intents = list(intents)

    def route(self, **kwargs: object) -> IntentDecision:
        intent = self._intents.pop(0) if self._intents else IntentType.EXECUTE
        return IntentDecision(type=intent, confidence=0.9, reason="seq_router")


class _CapturingModel:
    def __init__(self, propose_reply: str, reporter_reply: str) -> None:
        self._propose_reply = propose_reply
        self._reporter_reply = reporter_reply
        self.propose_prompts: list[str] = []

    def complete(self, *, system: str = "", prompt: str = "", temperature: float = 0.0):
        from jagent.ports import ModelReply

        if "建议合成器" in system:
            self.propose_prompts.append(prompt)
            return ModelReply(text=self._propose_reply)
        if "收尾总结者" in system:
            return ModelReply(text=self._reporter_reply)
        raise AssertionError(f"unexpected model call: {system[:40]}")


def _gather_app(tmp_path: Path) -> tuple[object, _CapturingModel]:
    model = _CapturingModel(
        propose_reply=json.dumps(ADVICE, ensure_ascii=False),
        reporter_reply="读取完成。",
    )
    app = build_app(
        tmp_path,
        options=BuildOptions(
                planner=DraftPlanner(
                [
                    ClarifyDraft(questions=(Question(slot="target", text="看哪个文件？"),)),
                    Plan(
                        steps=(
                            Step(
                                id="read",
                                tool="fs.read",
                                args={"path": "quote.txt"},
                                verify=Verify("ok", needs=("ok",)),
                            ),
                        ),
                    ),
                    Plan(
                        steps=(
                            Step(
                                id="read",
                                tool="fs.read",
                                args={"path": "quote.txt"},
                                verify=Verify("ok", needs=("ok",)),
                            ),
                        ),
                        then="advice",
                        evidence_requires=(EvidenceReq("read", "content"),),
                    ),
                ]
            ),
            router=_SeqRouter([IntentType.EXECUTE, IntentType.EXECUTE, IntentType.GATHER]),
            model=model,
        ),
    )
    (tmp_path / "ws" / "quote.txt").write_text("last_price=17.19\n", encoding="utf-8")
    return app, model


def test_gather_turn_logs_the_seven_layer_story(tmp_path, caplog) -> None:
    """Given 一轮 gather 任务（澄清→取数→建议），When 完成后翻 jagent.chain 日志，
    Then 七层关键行按序在场：route / plan frozen / evidence bundle / slots active /
    gate / advice outcome / delivery。"""
    caplog.set_level(logging.INFO, logger="jagent.chain")
    app, model = _gather_app(tmp_path)
    try:
        first = app.session.handle_turn("帮我看一下数据文件")
        assert first.status == "needs_input", f"前置失败：{first.status}"
        second = app.session.handle_turn("quote.txt", {"target": "quote.txt"})
        assert second.status == "answered", f"前置失败：{second.status}"
        third = app.session.handle_turn("给我一个判断：数据说明什么")
        assert third.status == "answered", f"前置失败：{third.status}"
        assert model.propose_prompts, "gather 应调用建议合成"
    finally:
        app.close()

    story = "\n".join(
        record.getMessage() for record in caplog.records if record.name == "jagent.chain"
    )

    layers = (
        "route",
        "plan frozen",
        "evidence bundle",
        "slots active",
        "gate ",
        "advice outcome",
        "delivery grounded",
    )
    for marker in layers:
        assert marker in story, f"七层日志缺 {marker} 层"
    # turn2 的 R2 投递先于 turn3 的建议链；建议链内 L7→L6 有序
    tail_markers = ["evidence bundle", "slots active", "gate ", "advice outcome"]
    tail_pos = [story.rindex(marker) for marker in tail_markers]
    assert tail_pos == sorted(tail_pos), "建议链日志乱序"
    assert story.rindex("delivery grounded") < tail_pos[0], "turn2 报告应先于 turn3 建议链"
    # 槽位生命周期（D-058）：clarify 链内 active=1，换话题后 stale=1
    assert "slots active active=0 stale=1" in story, "D-058：换话题后陈旧槽位应被过滤（日志可见）"
