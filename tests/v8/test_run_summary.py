"""run 收尾投递（R2 · grounded）：终态之后生成人话，过接地检查，带 regime 投递。

改造后（D-042 / 输出分级 v1）职责分工变了，这组测试跟着变：

- **Runner 不再调模型**：`report.rendered` 里的 summary 永远是模板（纯函数可重算，I8）；
- **模型在 Session 的投递步骤里**：草稿 + `numbers.grounded` / `directives.absent` 检查；
- 不合格/不可用 → 模板文本（`verified`）+ `fallback{bool,reason}`，不阻断事实；
- 一切判定字段（verdict / steps / remaining / budget）仍逐项来自受信 Result（I3）。
"""

from __future__ import annotations

from jagent.wiring import BuildOptions
from jagent.contracts import Budget, EventType, IntentType, Plan, Step, Verify
from jagent.wiring import build_app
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


def _plan(*, verify: str = "ok == true") -> Plan:
    return Plan(
        steps=(
            Step(
                id="s1",
                tool="fs.read",
                args={"path": "a.txt"},
                verify=Verify(verify, needs=("ok", "content")),
            ),
        )
    )


def _app(tmp_path, summarizer, *, plan: Plan | None = None, budget: Budget | None = None, file_text: str = "hello"):
    (tmp_path / "ws").mkdir(parents=True, exist_ok=True)
    (tmp_path / "ws" / "a.txt").write_text(file_text, encoding="utf-8")
    return build_app(
        tmp_path,
        options=BuildOptions(planner=DraftPlanner([plan or _plan()]),
        router=FixedRouter(IntentType.EXECUTE),
        budget=budget,
        summarizer=summarizer),
    )


def _delivered(app) -> list[dict]:
    return [e.payload for e in app.store.read() if e.type is EventType.ADVICE_DELIVERED]


def _report(app) -> dict:
    return [e.payload for e in app.store.read() if e.type is EventType.REPORT_RENDERED][-1]


def test_completed_run_text_is_the_draft_and_artifact_is_the_template(tmp_path) -> None:
    summarizer = RecordingSummarizer("读取了 [[s1.content]]，内容已交给后续步骤。")
    app = _app(tmp_path, summarizer)
    try:
        out = app.session.handle_turn("读一下 a.txt")
        report = _report(app)
        delivered = _delivered(app)[-1]
    finally:
        app.close()

    assert out.status == "answered"
    assert out.text == "1/1 步通过\n\n读取了 hello，内容已交给后续步骤。", "气泡 = 判定格 + 解读格"
    assert out.result is not None and out.result.summary == "1/1 步通过", "Result 仍是模板事实"
    assert report["result"]["summary"] == "1/1 步通过", "终态记录里没有模型文本（I8）"
    assert delivered["mode"] == "report"
    assert delivered["delivery"]["regime"] == "grounded"
    assert delivered["delivery"]["checks"] == ["directives.absent", "numbers.grounded"]
    assert delivered["delivery"]["grounds"], "接地文本必须指回事件 seq"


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
    app = _app(tmp_path, summarizer, plan=_plan(verify="content == 'other'"))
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


def test_repair_budget_note_reaches_the_drafter(tmp_path) -> None:
    """"转人工"这类运行侧补的说明在模板摘要里，事实包必须带上它。"""

    summarizer = RecordingSummarizer("断言失败，已转人工。")
    app = _app(
        tmp_path, summarizer,
        plan=_plan(verify="content == 'other'"),
        budget=Budget(max_repairs=0),
    )
    try:
        app.session.handle_turn("读一下 a.txt")
    finally:
        app.close()

    facts = summarizer.facts[-1]
    assert "修复预算" in facts["template_summary"] or "转人工" in facts["template_summary"]


def test_delivery_facts_carry_large_observations(tmp_path) -> None:
    """复述要能读到"结果"，不能用修复 prompt 的小预算把它剪没了。

    实测（2026-11-15，贵州茅台行情）：MCP 的 data 字段被 120 字符裁断，总结只能说
    "内容被截断"，用户要的价格根本没进事实包。投递侧的事实预算必须单独放大。
    """

    long_body = "x" * 1200 + "\nlast_price=17.19\n" + "y" * 400
    (tmp_path / "ws").mkdir(parents=True, exist_ok=True)
    (tmp_path / "ws" / "a.txt").write_text(long_body, encoding="utf-8")
    summarizer = RecordingSummarizer("读取完成：最新价 [[s1.content]] 元。")

    app = build_app(
        tmp_path,
        options=BuildOptions(planner=DraftPlanner([_plan()]),
        router=FixedRouter(IntentType.EXECUTE),
        summarizer=summarizer),
    )
    try:
        out = app.session.handle_turn("读一下 a.txt")
    finally:
        app.close()

    facts = summarizer.facts[-1]
    blob = repr(facts)
    assert "17.19" in blob, "长观测里的价格没进事实包（上下文预算太小）"
    assert "last_price=17.19" in out.text, "槽位应把观测原文填进正文（投递预算内不截断）"
    assert out.delivery is not None and out.delivery.regime.value == "grounded"



def test_broken_drafter_falls_back_to_template(tmp_path, caplog) -> None:
    import logging

    caplog.set_level(logging.WARNING, logger="jagent.chain")
    app = _app(tmp_path, BrokenSummarizer(RuntimeError("模型挂了")))
    try:
        out = app.session.handle_turn("读一下 a.txt")
        delivered = _delivered(app)[-1]
    finally:
        app.close()

    assert out.text == "1/1 步通过", "拿不到复述就退回模板，不编"
    assert out.delivery is not None and out.delivery.regime.value == "verified"
    assert delivered["delivery"]["fallback"]["reason"] == "model_unavailable"
    assert any("delivery downgraded" in record.message for record in caplog.records)


def test_blank_draft_falls_back_to_template(tmp_path) -> None:
    app = _app(tmp_path, RecordingSummarizer("   "))
    try:
        out = app.session.handle_turn("读一下 a.txt")
        delivered = _delivered(app)[-1]
    finally:
        app.close()

    assert out.text == "1/1 步通过"
    assert delivered["delivery"]["fallback"]["reason"] == "draft_empty"


def test_directive_draft_falls_back_to_template(tmp_path) -> None:
    app = _app(tmp_path, RecordingSummarizer("别等了，赶紧买入。"))
    try:
        out = app.session.handle_turn("读一下 a.txt")
        delivered = _delivered(app)[-1]
    finally:
        app.close()

    assert out.text == "1/1 步通过"
    assert delivered["delivery"]["fallback"]["reason"] == "directive"


def test_ungrounded_number_delivered_as_unverified(tmp_path) -> None:
    """诚实软失败（D-055/D-057）：手写数字不判对错，整段降档 unverified 照投。

    槽位渲染（D-057）之后，"数字已核对"只能由槽位构造达成；手写数字一律
    未核验 + 免责注列清单。99.9% 是编造的——风险方向是"真数字被标未核验"，
    不是"假数字被标已核对"（I3：unverified 永远不算通过）。
    """
    app = _app(tmp_path, RecordingSummarizer("读取完成，准确率 99.9%。"))
    try:
        out = app.session.handle_turn("读一下 a.txt")
        delivered = _delivered(app)[-1]
    finally:
        app.close()

    # 草稿不再被没收：模型原文 + 系统免责注一起可见（免责注由系统追加，模型不写）
    assert "读取完成，准确率 99.9%。" in out.text
    assert "手写数字未核对" in out.text and "99.9%" in out.text
    assert "99.9%" in delivered["advice"]["body"]

    delivery = delivered["delivery"]
    assert delivery["regime"] == "unverified"
    # 数字对账已退役：unverified 投递不再挂 numbers.grounded（那是槽位的徽章）
    assert delivery["checks"] == ["directives.absent"]
    # 未退模板（bool=False），降级原因含手写数字清单，留痕到事件
    assert delivery["fallback"]["bool"] is False
    assert delivery["fallback"]["reason"].startswith("prose_numbers:")
    assert "99.9%" in delivery["fallback"]["reason"]
    # 没有槽位 → 没有 grounds（不假装可溯源）
    assert delivery["grounds"] == []


def test_slot_draft_renders_observation_and_stays_grounded(tmp_path) -> None:
    """槽位是数字的唯一合法通道：代码从观测填数，草稿保持 grounded。"""

    app = _app(tmp_path, RecordingSummarizer("读取完成：文件数值 [[s1.content:.2f]]。"), file_text="17.19")
    try:
        out = app.session.handle_turn("读一下 a.txt")
        delivered = _delivered(app)[-1]
    finally:
        app.close()

    # 槽位被观测值替换（代码做的舍入），数字与事实逐字一致
    assert out.text == "1/1 步通过\n\n读取完成：文件数值 17.19。"
    delivery = delivered["delivery"]
    assert delivery["regime"] == "grounded"
    assert "numbers.grounded" in delivery["checks"]
    assert delivery["grounds"], "槽位引用的步骤必须能指回事件 seq"


def test_artifact_slot_renders_deliverable_verbatim_with_hash(tmp_path) -> None:
    """制品通道（D-058 格子·交付本体）：文件内容逐字渲染 + sha256 引用。"""

    app = _app(
        tmp_path,
        RecordingSummarizer("读取完成，交付如下：[[s1.artifact:0]]"),
        file_text="《读李义山集》沧海月明珠有泪。",
    )
    try:
        out = app.session.handle_turn("读一下 a.txt")
        delivered = _delivered(app)[-1]
    finally:
        app.close()

    assert "《读李义山集》沧海月明珠有泪。" in out.text, "制品内容必须逐字在场"
    assert "sha256:" in out.text, "哈希引用必须在场（审计可回查）"
    delivery = delivered["delivery"]
    assert delivery["regime"] == "grounded"
    artifact_claims = [c for c in delivery["claims"] if c["kind"] == "artifact"]
    assert artifact_claims, "制品主张必须机读在场"
    assert artifact_claims[0]["sha256"], "制品主张带全文哈希"


def test_artifact_content_with_digits_is_not_labeled_prose(tmp_path) -> None:
    """审计修复回归钉：制品内容里的数字是系统渲染，不算手写（regime 保持 grounded）。"""

    app = _app(
        tmp_path,
        RecordingSummarizer("读取完成，交付如下：[[s1.artifact:0]]"),
        file_text="2023年报：营收增长 12%",
    )
    try:
        out = app.session.handle_turn("读一下 a.txt")
        delivered = _delivered(app)[-1]
    finally:
        app.close()

    assert "2023年报" in out.text and "12%" in out.text
    delivery = delivered["delivery"]
    assert delivery["regime"] == "grounded", "制品数字被误登记为手写（审计阻断 1 回归）"
    assert not [c for c in delivery["claims"] if c["kind"] == "prose_number"], (
        "制品内容不得进入手写数字登记"
    )


def test_slot_with_bad_reference_is_unverified_not_template(tmp_path) -> None:
    """槽位引用不存在的字段 →（数据缺失）+ unverified 照投，不退模板（梯度统一）。"""

    app = _app(tmp_path, RecordingSummarizer("读取完成：数值 [[s1.price]]。"))
    try:
        out = app.session.handle_turn("读一下 a.txt")
        delivered = _delivered(app)[-1]
    finally:
        app.close()

    assert "（数据缺失）" in out.text
    delivery = delivered["delivery"]
    assert delivery["regime"] == "unverified"
    assert delivery["fallback"]["reason"].startswith("slots_unresolved:s1.price")


def test_no_drafter_keeps_the_template_text(tmp_path) -> None:
    app = _app(tmp_path, None)
    try:
        out = app.session.handle_turn("读一下 a.txt")
        delivered = _delivered(app)[-1]
    finally:
        app.close()

    assert out.text == "1/1 步通过"
    assert delivered["delivery"]["regime"] == "verified"


def test_one_delivery_per_run(tmp_path) -> None:
    """一次 run 只有一条投递（禁止两套叙事，宪法 §4.5）。"""

    app = _app(tmp_path, RecordingSummarizer("读到了 hello。"))
    try:
        app.session.handle_turn("读一下 a.txt")
        delivered = _delivered(app)
    finally:
        app.close()

    assert [p["mode"] for p in delivered] == ["report"]
