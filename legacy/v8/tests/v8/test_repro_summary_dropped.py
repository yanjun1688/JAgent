"""回归钉：收尾总结不能被没收，事实也要并排在场（thin-delivery wave 重写）。

历史（2026-11-15，qwen3.8-27b，run_c1dac42fcd2c，兖矿能源）：
`scan_reply` 是**闲聊 reply** 的扫描器，用它去判"复述本次观测"的文本，把 17.19 元
判成捏造，用户只看到"1/1 步通过"。

本 wave 之后契约变了，但这条回归意图不变：**观测里的真实数字必须能到用户眼前**。
区别是到达方式——不再靠模型写槽位，而是事实块直接给（模型的话只作解读）。
"""

from __future__ import annotations

import json

from jagent.api.app import _message
from jagent.contracts import Budget
from jagent.wiring import BuildOptions, build_app

#: 观测里的真实价格（工具返回 / 文件内容都用它）。
PRICE = "17.19"

PLAN_READ_PRICE = json.dumps(
    {
        "steps": [
            {
                "id": "s1",
                "tool": "fs.read",
                "args": {"path": "quote.txt"},
                "depends_on": [],
                "verify": {"postcondition": "observation_present", "params": {}, "needs": ["content"]},
                "on_fail": "repair",
                "gated": False,
            }
        ]
    },
    ensure_ascii=False,
)


class _Model:
    """三路桩：router 固定 execute、planner 回计划、收尾总结回一段带价格的复述。"""

    def __init__(self, summary: str) -> None:
        self.summary = summary
        self.calls: list[str] = []

    def complete(self, *, system: str = "", prompt: str = "", temperature: float = 0.0):
        from jagent.ports import ModelReply

        if "收尾总结" in system:
            self.calls.append("reporter")
            return ModelReply(text=self.summary)
        if "计划器" in system:
            self.calls.append("planner")
            return ModelReply(text=PLAN_READ_PRICE)
        self.calls.append("router")
        return ModelReply(text='{"type":"execute","confidence":0.92,"reason":"读行情文件"}')


def _plan_app(tmp_path, model: _Model):
    (tmp_path / "ws").mkdir(parents=True, exist_ok=True)
    (tmp_path / "ws" / "quote.txt").write_text(PRICE, encoding="utf-8")
    return build_app(tmp_path, options=BuildOptions(model=model, budget=Budget(auto_approve_tools=("shell.exec",))))


def test_observed_price_always_reaches_the_user(tmp_path) -> None:
    """观测里有 17.19 → 用户一定看得到（现在是事实块给的，不是槽位渲染的）。"""

    model = _Model("读取完成：行情文件里的最新价是 17.19 元。")
    app = _plan_app(tmp_path, model)
    try:
        outcome = app.session.handle_turn("读一下行情文件")
    finally:
        app.close()

    assert outcome.status == "answered", outcome.text
    assert outcome.text.startswith("【事实】"), "事实块先给"
    assert PRICE in outcome.text, f"观测里的价格丢了：{outcome.text!r}"
    assert outcome.text.endswith("读取完成：行情文件里的最新价是 17.19 元。"), "解读接在后面"
    assert _message(outcome) == outcome.text, "API 给面板的 message 也必须是这句（不是模板摘要）"


def test_fabricated_number_is_delivered_without_a_label(tmp_path) -> None:
    """模型编的数字照常投递、不贴标签；事实块并排在场，用户自己对。"""

    model = _Model(f"读取完成：文件里的最新价是 {PRICE} 元，准确率 99.9%。")
    app = _plan_app(tmp_path, model)
    try:
        outcome = app.session.handle_turn("读一下行情文件")
    finally:
        app.close()

    assert PRICE in outcome.text
    assert "99.9" in outcome.text, "不再因为数字没收内容"
    assert "未核验" not in outcome.text and "未经核对" not in outcome.text, "不再贴未核验标签"
    assert outcome.delivery is not None
    assert outcome.delivery.fallback == {}
    assert _message(outcome) == outcome.text
