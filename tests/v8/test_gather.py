"""gather 闭环（E19）——thin-delivery 之后的契约。

旧契约（D-002/D-022）是「证据 → Propose → 过闸 → 建议」，闸门负责
mode/partial/citation/fallback。本 wave 之后只剩两半：

* **事实**：``render_evidence`` 只渲染计划声明的字段，「未取到」置顶；
* **解读**：``Propose`` 合成的那段，清洗旧语法后直接投递。

因此这里不再断言 gate.checked / citation / partial / regime——那些机制已删。
保留的断言只钉用户可见行为：证据到了、缺什么说清、建议照投、挂起不合成。
"""

from __future__ import annotations

from pathlib import Path

import pytest

from jagent.contracts import (
    Advice,
    EventType,
    EvidenceReq,
    Idempotency,
    IntentType,
    Plan,
    SideEffect,
    Step,
    ToolResult,
    ToolSpec,
    Verify,
)
from jagent.agent.propose import ProposeError
from jagent.wiring import BuildOptions, build_app
from tests.support import DraftPlanner, FixedRouter


class FakePropose:
    """记录 compose 入参并返回固定建议；不联网。"""

    def __init__(self, advice: Advice) -> None:
        self.advice = advice
        self.calls: list[dict] = []

    def compose(self, **kwargs) -> Advice:
        self.calls.append(kwargs)
        return self.advice


def _read_plan(*, then: str | None = "advice") -> Plan:
    return Plan(
        steps=(
            Step(
                id="read",
                tool="fs.read",
                args={"path": "doc.md"},
                verify=Verify("len(content) > 0", needs=("content",)),
            ),
        ),
        then=then,
        evidence_requires=(EvidenceReq(step_id="read", field="content"),),
    )


def _app(tmp_path: Path, plan: Plan, advice: Advice):
    propose = FakePropose(advice)
    app = build_app(
        tmp_path,
        options=BuildOptions(planner=DraftPlanner([plan]),
        router=FixedRouter(IntentType.GATHER),
        propose=propose),
    )
    (app.root / "ws" / "doc.md").write_text("hello\n", encoding="utf-8")
    return app, propose


def test_gather_runs_the_plan_then_composes_from_evidence(tmp_path: Path) -> None:
    advice = Advice(body="文件存在，内容非空。", framework=("先核对来源。",))
    app, propose = _app(tmp_path, _read_plan(), advice)
    try:
        out = app.session.handle_turn("先看文件再判断")
        events = app.store.read()
    finally:
        app.close()

    assert out.status == "answered"
    assert app.session.planner.calls == 1, "计划只起草一次"
    assert len(propose.calls) == 1, "收尾走 Propose，不复用 Planner.plan（D-004）"
    call = propose.calls[0]
    assert call["then"] == "advice"
    assert [item.step_id for item in call["evidence"].items] == ["read"]

    delivered = [e for e in events if e.type is EventType.ADVICE_DELIVERED][-1]
    assert delivered.payload["mode"] == "advice"
    assert delivered.payload["delivery"]["facts"].startswith("【事实】")
    assert "content = hello" in delivered.payload["delivery"]["facts"]
    assert "文件存在" in delivered.payload["delivery"]["interpretation"]
    assert "【事实】" in out.text and "文件存在" in out.text


def test_missing_required_evidence_is_shown_first_and_advice_still_delivered(tmp_path: Path) -> None:
    plan = Plan(
        steps=(
            Step(
                id="read",
                tool="fs.read",
                args={"path": "nope.md"},
                verify=Verify("len(content) > 0", needs=("content",)),
            ),
        ),
        then="advice",
        evidence_requires=(EvidenceReq(step_id="read", field="content"),),
    )
    app, propose = _app(tmp_path, plan, Advice(body="文件读不到，先补路径。"))
    try:
        out = app.session.handle_turn("先看文件再判断")
        events = app.store.read()
    finally:
        app.close()

    assert len(propose.calls) == 1
    assert [req.field for req in propose.calls[0]["missing"]] == ["content"]
    facts = [e for e in events if e.type is EventType.ADVICE_DELIVERED][-1].payload["delivery"]["facts"]
    assert facts.splitlines()[1].startswith("未取到：read.content"), "缺什么必须第一行看到"
    assert out.status == "answered"
    assert "文件读不到" in out.text, "缺证据也照投建议（用户裁决 2026-11-22）"


def test_non_required_failure_is_visible_in_facts(tmp_path: Path) -> None:
    plan = Plan(
        steps=(
            Step(
                id="read",
                tool="fs.read",
                args={"path": "doc.md"},
                verify=Verify("len(content) > 0", needs=("content",)),
            ),
            Step(
                id="optional",
                tool="fs.read",
                args={"path": "missing.md"},
                required=False,
                verify=Verify("len(content) > 0", needs=("content",)),
            ),
        ),
        then="advice",
        evidence_requires=(EvidenceReq(step_id="read", field="content"),),
    )
    app, _ = _app(tmp_path, plan, Advice(body="主证据在，附带的没拿到。"))
    try:
        out = app.session.handle_turn("先看文件再判断")
    finally:
        app.close()

    assert "optional · failed" in out.text, "失败步照样列在事实里"


def test_empty_plan_goes_straight_to_propose_without_a_run(tmp_path: Path) -> None:
    plan = Plan(steps=(), then="advice")
    app, propose = _app(tmp_path, plan, Advice(body="只给通用框架。", framework=("先写清目标。",)))
    try:
        out = app.session.handle_turn("给个框架")
        events = app.store.read()
    finally:
        app.close()

    assert out.status == "answered"
    assert len(propose.calls) == 1
    assert not [e for e in events if e.type is EventType.RUN_STARTED]
    delivered = [e for e in events if e.type is EventType.ADVICE_DELIVERED][-1]
    assert "（本次没有取数）" in delivered.payload["delivery"]["facts"]


def test_pending_gather_is_composed_only_after_resume(tmp_path: Path) -> None:
    plan = Plan(
        steps=(
            Step(
                id="read",
                tool="fs.read",
                args={"path": "doc.md"},
                gated=True,
                verify=Verify("len(content) > 0", needs=("content",)),
            ),
        ),
        then="advice",
        evidence_requires=(EvidenceReq(step_id="read", field="content"),),
    )
    app, propose = _app(tmp_path, plan, Advice(body="文件存在。"))
    try:
        first = app.session.handle_turn("先看文件再判断")
        assert first.status == "waiting_human"
        assert propose.calls == [], "挂起时不合成"
        resumed = app.session.resume_run(first.run_id, "approve")
        events = app.store.read()
    finally:
        app.close()

    assert resumed.status == "answered"
    assert len(propose.calls) == 1
    assert len([e for e in events if e.type is EventType.ADVICE_DELIVERED]) == 1


@pytest.mark.parametrize("omitted", [0, 2])
def test_evidence_bundle_truncates_observations_and_counts_omitted(tmp_path: Path, omitted: int) -> None:
    count = 8 + omitted
    plan = Plan(
        steps=tuple(
            Step(
                id=f"s{i}",
                tool="fs.read",
                args={"path": "doc.md"},
                verify=Verify("len(content) > 0", needs=("content",)),
            )
            for i in range(count)
        ),
        then="advice",
    )
    app, _ = _app(tmp_path, plan, Advice(body="只给框架。"))
    run_id = "run_evidence"
    try:
        for i in range(count):
            long_value = "x" * 700 if i == count - 1 else "ok"
            app.writer.emit(
                EventType.STEP_FINISHED,
                {
                    "step_id": f"s{i}",
                    "status": "failed" if i == 0 else "ok",
                    "artifact_refs": [f"art-{i}"],
                    "observations": {"content": long_value},
                },
                run_id=run_id,
                step_id=f"s{i}",
            )
        bundle = app.session._evidence_bundle(run_id, plan)
    finally:
        app.close()

    assert bundle.omitted_steps == omitted
    assert len(bundle.items) == 8
    assert bundle.items[-1].truncated == ("content",)
    assert len(bundle.items[-1].observations["content"]) == 600


def test_failed_run_with_pending_downstream_does_not_compose(tmp_path: Path) -> None:
    """C4-01 探针：a passed / b failed / c pending -> 不算 settled，不合成。"""
    plan = Plan(
        steps=(
            Step(id="a", tool="fs.read", args={"path": "doc.md"}, verify=Verify("len(content) > 0", needs=("content",))),
            Step(
                id="b",
                tool="fs.read",
                args={"path": "missing.md"},
                depends_on=("a",),
                verify=Verify("len(content) > 0", needs=("content",)),
            ),
            Step(
                id="c",
                tool="fs.read",
                args={"path": "doc.md"},
                depends_on=("b",),
                verify=Verify("len(content) > 0", needs=("content",)),
            ),
        ),
        then="advice",
        evidence_requires=(EvidenceReq("a", "content"),),
    )
    app, propose = _app(tmp_path, plan, Advice(body="只给框架。"))
    try:
        out = app.session.handle_turn("先看文件再判断")
        events = app.store.read()
        run = next(iter(app.world.runs.values()))
        statuses = {step_id: state.status for step_id, state in run.steps.items()}
    finally:
        app.close()

    assert statuses == {"a": "passed", "b": "failed", "c": "pending"}
    assert propose.calls == [], "还有 pending 步时 E19 不合成"
    modes = [e.payload.get("mode") for e in events if e.type is EventType.ADVICE_DELIVERED]
    assert modes in ([], ["report"]), f"失败 run 不该合成建议：{modes}"
    assert out.status == "answered"


# --------------------------------------------------------------------------- #
# MCP 嵌套载荷：服务端数据形状不受控——事实块原样显示声明字段
# --------------------------------------------------------------------------- #

_MCP_META_SPEC = ToolSpec(
    name="mcp.meta.search",
    version="1",
    args_schema={"type": "object", "properties": {"q": {"type": "string"}}, "required": ["q"]},
    side_effect=SideEffect.NONE,
    idempotency=Idempotency.NATURAL,
    error_codes=("not_found", "tool_exception"),
    timeout_s=10.0,
    readonly=True,
    description="测试用：返回嵌套 item 数组的检索载荷。",
    observations=("ok", "data"),
)


def test_gather_shows_nested_mcp_payload_verbatim(tmp_path: Path) -> None:
    plan = Plan(
        steps=(
            Step(
                id="step_1",
                tool="mcp.meta.search",
                args={"q": "兖矿能源"},
                verify=Verify("ok", needs=("ok",)),
            ),
        ),
        then="advice",
        evidence_requires=(EvidenceReq(step_id="step_1", field="data"),),
    )
    app, _ = _app(
        tmp_path,
        plan,
        Advice(body="查询到目标标的：兖矿能源（600188.SH）。"),
    )
    app.registry.add(
        _MCP_META_SPEC,
        lambda args, workspace, timeout: ToolResult(
            ok=True,
            data={"data": {"item": [{"thscode": "600188.SH", "name": "兖矿能源"}]}},
        ),
    )
    try:
        out = app.session.handle_turn("查一下兖矿能源")
    finally:
        app.close()

    assert "600188.SH" in out.text, "声明字段原样进事实块（嵌套 JSON 不猜结构）"
    assert "查询到目标标的" in out.text

class FailingPropose:
    """合成失败（模型输出不合法/不可用）：只能退回事实块，不能什么都不投。"""

    def __init__(self) -> None:
        self.calls = 0

    def compose(self, **kwargs):
        self.calls += 1
        raise ProposeError("模型输出不是合法 JSON")


def test_compose_failure_still_delivers_the_facts(tmp_path: Path) -> None:
    """回归（2026-11-22 线上）：E19 合成失败曾走 _handed_off，气泡只剩「8/8 步通过」。"""

    propose = FailingPropose()
    app = build_app(
        tmp_path,
        options=BuildOptions(
            planner=DraftPlanner([_read_plan()]),
            router=FixedRouter(IntentType.GATHER),
            propose=propose,
        ),
    )
    (app.root / "ws" / "doc.md").write_text("hello\n", encoding="utf-8")
    try:
        out = app.session.handle_turn("先看文件再判断")
        events = app.store.read()
    finally:
        app.close()

    assert propose.calls == 1
    assert out.status == "answered"
    assert out.text.startswith("【事实】"), "合成失败也必须给事实块"
    assert "content: hello" in out.text
    delivered = [e for e in events if e.type is EventType.ADVICE_DELIVERED][-1]
    assert delivered.payload["mode"] == "report"
    assert delivered.payload["delivery"]["interpretation"] == ""
