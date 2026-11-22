"""run 收尾投递（thin-delivery wave）：事实块 + 模型解读，两半分开。

契约（本 wave 取代 D-058 的分格模型）：

- **事实块**：代码从 fold 投影排版，模型碰不到；模型挂了也照常产出；
- **解读**：模型看着事实包写的一段话，不做数字对账、不下档、不参与判定；
- 解读里残留的 `[[...]]`（我们自己的旧槽位语法）会被删掉——那是清理我们
  自己的标记，不是检查模型说得对不对；
- 模型不可用 / 空草稿 / 指令句：只给事实块 + `fallback{reason}`。
"""

from __future__ import annotations

from jagent.contracts import Budget, EventType, IntentType, Plan, Step, Verify
from jagent.wiring import BuildOptions, build_app
from tests.support import DraftPlanner, FixedRouter


class RecordingSummarizer:
    """记录事实包，回一段可指定文本。"""

    def __init__(self, text: str = "读取了 a.txt，内容已交给后续步骤。") -> None:
        self.text = text
        self.facts: list[dict] = []

    def summarize(self, facts: dict) -> str:
        self.facts.append(facts)
        return self.text


class BrokenSummarizer:
    def __init__(self, exc: BaseException) -> None:
        self.exc = exc

    def summarize(self, facts: dict) -> str:
        raise self.exc


def _plan(*, failing: bool = False) -> Plan:
    # 默认合同通过（content 存在）；failing 用一个 fs.read 没声明的观测，
    # 让 Verifier 走合同 fail-closed（不靠已被删除的表达式）。
    verify = Verify("observation_present", {"name": "stderr"}) if failing else Verify("observation_present")
    return Plan(
        steps=(
            Step(
                id="s1",
                tool="fs.read",
                args={"path": "a.txt"},
                verify=verify,
            ),
        )
    )


def _app(tmp_path, summarizer, *, plan: Plan | None = None, budget: Budget | None = None, file_text: str = "hello"):
    (tmp_path / "ws").mkdir(parents=True, exist_ok=True)
    (tmp_path / "ws" / "a.txt").write_text(file_text, encoding="utf-8")
    return build_app(
        tmp_path,
        options=BuildOptions(
            planner=DraftPlanner([plan or _plan()]),
            router=FixedRouter(IntentType.EXECUTE),
            budget=budget,
            summarizer=summarizer,
        ),
    )


def _delivered(app) -> list[dict]:
    return [e.payload for e in app.store.read() if e.type is EventType.ADVICE_DELIVERED]


def _report(app) -> dict:
    return [e.payload for e in app.store.read() if e.type is EventType.REPORT_RENDERED][-1]


def test_bubble_is_facts_block_then_interpretation(tmp_path) -> None:
    """气泡 = 事实块 + 空行 + 解读；事实在前，模型的话在后。"""

    app = _app(tmp_path, RecordingSummarizer("读到了 hello。"))
    try:
        out = app.session.handle_turn("读一下 a.txt")
        report = _report(app)
        delivered = _delivered(app)[-1]
    finally:
        app.close()

    assert out.status == "answered"
    assert out.text.startswith("【事实】"), "事实块必须在最前面（用户先看事实）"
    assert "hello" in out.text, "工具输出要出现在事实块里"
    assert out.text.endswith("读到了 hello。"), "解读接在事实块后面"
    assert "\n\n" in out.text
    assert out.result is not None and out.result.summary == "执行完成：1/1 步；1 步有合同证据，0 步仅执行成功。", (
        "Result 仍是模板事实"
    )
    assert report["result"]["summary"] == "执行完成：1/1 步；1 步有合同证据，0 步仅执行成功。", (
        "终态记录里没有模型文本（I8）"
    )
    assert delivered["mode"] == "report"
    assert delivered["delivery"]["facts"].startswith("【事实】")
    assert delivered["delivery"]["interpretation"] == "读到了 hello。"


def test_draft_does_not_change_the_verdict_or_steps(tmp_path) -> None:
    app = _app(tmp_path, RecordingSummarizer("随便写点什么，反正没有数字。"))
    try:
        out = app.session.handle_turn("读一下 a.txt")
    finally:
        app.close()

    assert out.result is not None
    assert out.result.verdict.value == "completed"
    assert [s.status for s in out.result.steps] == ["passed"]
    assert out.result.remaining_plan == ()


def test_failed_run_gets_a_draft_with_the_failure_facts(tmp_path) -> None:
    summarizer = RecordingSummarizer("读取成功，但断言没通过。")
    app = _app(tmp_path, summarizer, plan=_plan(failing=True))
    try:
        out = app.session.handle_turn("读一下 a.txt")
    finally:
        app.close()

    assert out.status == "answered" and out.result is not None
    assert out.result.verdict.value == "failed"
    facts = summarizer.facts[-1]
    assert facts["verdict"] == "failed"
    assert facts["steps"][0]["status"] == "failed"
    assert facts["steps"][0]["failure_class"], "失败分类必须来自受信组件"
    assert facts["fail_reason"], "失败原因必须进事实包"
    assert "失败原因" in out.text, "事实块要把失败原因直接写给用户"


def test_repair_budget_note_reaches_the_drafter(tmp_path) -> None:
    """ "转人工"这类运行侧补的说明在模板摘要里，事实包必须带上它。"""

    summarizer = RecordingSummarizer("断言失败，已转人工。")
    app = _app(
        tmp_path,
        summarizer,
        plan=_plan(failing=True),
        budget=Budget(max_repairs=0),
    )
    try:
        app.session.handle_turn("读一下 a.txt")
    finally:
        app.close()

    facts = summarizer.facts[-1]
    assert "修复预算" in facts["template_summary"] or "转人工" in facts["template_summary"]


def test_delivery_facts_carry_large_observations(tmp_path) -> None:
    """事实包与事实块都要能看到长观测里的关键值（投递侧预算单独放大）。"""

    long_body = "x" * 1200 + "\nlast_price=17.19\n" + "y" * 400
    (tmp_path / "ws").mkdir(parents=True, exist_ok=True)
    (tmp_path / "ws" / "a.txt").write_text(long_body, encoding="utf-8")
    summarizer = RecordingSummarizer("读取完成：最新价 17.19 元。")

    app = build_app(
        tmp_path,
        options=BuildOptions(
            planner=DraftPlanner([_plan()]), router=FixedRouter(IntentType.EXECUTE), summarizer=summarizer
        ),
    )
    try:
        out = app.session.handle_turn("读一下 a.txt")
    finally:
        app.close()

    blob = repr(summarizer.facts[-1])
    assert "17.19" in blob, "长观测里的价格没进事实包（上下文预算太小）"
    assert "last_price=17.19" in out.text, "事实块要能读到关键值"


def test_broken_drafter_still_delivers_facts(tmp_path, caplog) -> None:
    import logging

    caplog.set_level(logging.WARNING, logger="jagent.chain")
    app = _app(tmp_path, BrokenSummarizer(RuntimeError("模型挂了")))
    try:
        out = app.session.handle_turn("读一下 a.txt")
        delivered = _delivered(app)[-1]
    finally:
        app.close()

    assert out.text.startswith("【事实】") and "1/2" not in out.text
    assert "hello" in out.text, "模型挂了，事实照常给"
    assert out.delivery is not None and out.delivery.interpretation == ""
    assert delivered["delivery"]["fallback"]["reason"] == "model_unavailable"
    assert any("delivery downgraded" in record.message for record in caplog.records)


def test_blank_draft_still_delivers_facts(tmp_path) -> None:
    app = _app(tmp_path, RecordingSummarizer("   "))
    try:
        out = app.session.handle_turn("读一下 a.txt")
        delivered = _delivered(app)[-1]
    finally:
        app.close()

    assert out.text.startswith("【事实】")
    assert "hello" in out.text
    assert delivered["delivery"]["fallback"]["reason"] == "draft_empty"


def test_directive_draft_is_dropped_but_facts_stay(tmp_path) -> None:
    app = _app(tmp_path, RecordingSummarizer("别等了，赶紧买入。"))
    try:
        out = app.session.handle_turn("读一下 a.txt")
        delivered = _delivered(app)[-1]
    finally:
        app.close()

    assert "买入" not in out.text, "指令句不进气泡（安全绊网仍在）"
    assert out.text.startswith("【事实】")
    assert delivered["delivery"]["fallback"]["reason"] == "directive"


def test_handwritten_numbers_are_delivered_without_any_label(tmp_path) -> None:
    """新契约：不检查模型写的数字——事实块在旁边，用户自己对。"""

    app = _app(tmp_path, RecordingSummarizer("读取完成，准确率 99.9%。"))
    try:
        out = app.session.handle_turn("读一下 a.txt")
        delivered = _delivered(app)[-1]
    finally:
        app.close()

    assert "99.9%" in out.text, "不再因为手写数字没收内容"
    assert "未核对" not in out.text and "未核验" not in out.text, "不再贴未核验标签"
    assert "99.9%" in delivered["advice"]["body"]
    assert delivered["delivery"]["fallback"] == {}


def test_legacy_slot_syntax_is_scrubbed_from_the_draft(tmp_path) -> None:
    """模型若仍写旧槽位语法，删掉那段——这是我们自己的标记，不该漏给用户。"""

    app = _app(tmp_path, RecordingSummarizer("读取了 [[s1.content]]，内容已交给后续步骤。"))
    try:
        out = app.session.handle_turn("读一下 a.txt")
    finally:
        app.close()

    assert "[[" not in out.text and "]]" not in out.text
    assert "读取了 " in out.text and "内容已交给后续步骤。" in out.text


def test_no_drafter_still_delivers_facts(tmp_path) -> None:
    app = _app(tmp_path, None)
    try:
        out = app.session.handle_turn("读一下 a.txt")
        delivered = _delivered(app)[-1]
    finally:
        app.close()

    assert out.text.startswith("【事实】")
    assert "hello" in out.text
    assert delivered["delivery"]["interpretation"] == ""


def test_one_delivery_per_run(tmp_path) -> None:
    """一次 run 只有一条投递（禁止两套叙事，宪法 §4.5）。"""

    app = _app(tmp_path, RecordingSummarizer("读到了 hello。"))
    try:
        app.session.handle_turn("读一下 a.txt")
        delivered = _delivered(app)
    finally:
        app.close()

    assert len(delivered) == 1
