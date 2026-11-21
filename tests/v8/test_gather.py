"""Wave 2 · C4 · gather 闭环（E19 / D-002 / D-004）。

只做会话级接线，不改 gate 判定：

* ``then="advice"`` + run 终态 + 所有步 settled -> 用 ``Propose.compose`` 合成；
* 证据来自 ``step.finished``（600 字截断、artifact_ids、failed 步也带上）；
* ``missing`` 只来自 ``jagent.evidence.missing``；``mode`` / ``partial`` 只复制 gate；
* 挂起不合成，恢复后到终态再合成；空计划直接 Propose（不建 run）。
"""

from __future__ import annotations

from jagent.wiring import BuildOptions
from pathlib import Path

import json

import pytest

from jagent.contracts import (
    Idempotency,
    SideEffect,
    ToolResult,
    ToolSpec,
    Advice,
    Citation,
    EventType,
    EvidenceReq,
    IntentType,
    Plan,
    Step,
    Verify,
)
from jagent.agent.delivery import SYSTEM_SEPARATOR
from jagent.wiring import build_app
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
    advice = Advice(
        body="文件存在，内容非空。",
        risks=("信息风险：只基于这一次观测。",),
        framework=("先核对来源。",),
        refs=(Citation(step_id="read", field="content", label="文件内容"),),
    )
    app, propose = _app(tmp_path, _read_plan(), advice)
    try:
        out = app.session.handle_turn("先看文件再判断")
        events = app.store.read()
    finally:
        app.close()

    assert out.status == "answered"
    # 计划只起草一次；收尾走 Propose，不复用 Planner.plan（D-004）。
    assert app.session.planner.calls == 1
    assert len(propose.calls) == 1
    call = propose.calls[0]
    assert call["then"] == "advice"
    assert call["missing"] == ()
    assert call["evidence"].run_id
    assert [item.step_id for item in call["evidence"].items] == ["read"]

    gate = [e for e in events if e.type is EventType.GATE_CHECKED][-1]
    assert gate.payload["mode"] == "grounded"
    assert gate.payload["partial"] is False
    assert gate.payload["fallback"] == {"bool": False, "reason": ""}
    assert gate.payload["citations"][0]["seq"] is not None

    delivered = [e for e in events if e.type is EventType.ADVICE_DELIVERED][-1]
    assert delivered.payload["mode"] == "grounded"
    assert delivered.payload["partial"] is False
    assert delivered.payload["advice"]["refs"][0]["seq"] is not None
    assert delivered.payload["evidence"]["run_id"] == call["evidence"].run_id
    assert delivered.payload["evidence"]["citations"][0]["seq"] is not None
    # 文本里的来源行用回填后的 seq 渲染。
    assert "read#" in out.text


def test_missing_required_evidence_falls_back_as_insufficient(tmp_path: Path) -> None:
    # 必需步读不到文件：run failed，证据里没有 content -> missing 一项。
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
    advice = Advice(body="文件内容为空。", refs=(Citation("read", "content"),))
    app, propose = _app(tmp_path, plan, advice)
    try:
        out = app.session.handle_turn("先看文件再判断")
        events = app.store.read()
    finally:
        app.close()

    assert len(propose.calls) == 1
    assert [req.field for req in propose.calls[0]["missing"]] == ["content"]
    gate = [e for e in events if e.type is EventType.GATE_CHECKED][-1]
    assert gate.payload["mode"] == "insufficient_evidence"
    assert gate.payload["pass"] is False
    assert gate.payload["fallback"] == {"bool": True, "reason": "evidence_incomplete"}
    delivered = [e for e in events if e.type is EventType.ADVICE_DELIVERED][-1]
    assert delivered.payload["mode"] == "insufficient_evidence"
    assert delivered.payload["fallback"]["bool"] is True
    assert "证据" in out.text or "EVIDENCE" in out.text


def test_non_required_failure_composes_grounded_partial_with_system_line(tmp_path: Path) -> None:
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
    model_body = "文件存在，内容非空。"
    advice = Advice(
        body=model_body,
        refs=(Citation(step_id="read", field="content", label="文件内容"),),
    )
    app, propose = _app(tmp_path, plan, advice)
    try:
        out = app.session.handle_turn("先看文件再判断")
        events = app.store.read()
    finally:
        app.close()

    assert len(propose.calls) == 1
    gate = [e for e in events if e.type is EventType.GATE_CHECKED][-1]
    assert gate.payload["mode"] == "grounded"
    assert gate.payload["partial"] is True
    delivered = [e for e in events if e.type is EventType.ADVICE_DELIVERED][-1]
    assert delivered.payload["mode"] == "grounded"
    assert delivered.payload["partial"] is True
    # 系统行在模型正文之外：模型输出里没有，投递文本的系统段里有。
    model_part, system_part = out.text.split(SYSTEM_SEPARATOR, 1)
    assert "1 步未成功" in system_part
    assert "1 步未成功" not in model_part
    assert "1 步未成功" not in model_body


def test_empty_plan_goes_straight_to_propose_without_a_run(tmp_path: Path) -> None:
    plan = Plan(steps=(), then="advice")
    advice = Advice(body="只给通用框架。", framework=("先写清目标。",))
    app, propose = _app(tmp_path, plan, advice)
    try:
        out = app.session.handle_turn("给个框架")
        events = app.store.read()
    finally:
        app.close()

    assert out.status == "answered"
    assert len(propose.calls) == 1
    assert not [e for e in events if e.type is EventType.RUN_STARTED]
    assert not [e for e in events if e.type is EventType.PLAN_FROZEN]
    gate = [e for e in events if e.type is EventType.GATE_CHECKED][-1]
    assert gate.payload["mode"] == "framework"
    assert gate.payload["violations"] == []
    delivered = [e for e in events if e.type is EventType.ADVICE_DELIVERED][-1]
    assert delivered.payload["mode"] == "framework"
    assert delivered.payload["advice"]["refs"] == []
    assert delivered.payload["evidence"]["citations"] == []


def test_pending_gather_is_composed_only_after_resume(tmp_path: Path) -> None:
    plan = Plan(
        steps=(
            Step(
                id="read",
                tool="fs.read",
                args={"path": "doc.md"},
                gated=True,  # 人工确认：先挂起
                verify=Verify("len(content) > 0", needs=("content",)),
            ),
        ),
        then="advice",
        evidence_requires=(EvidenceReq(step_id="read", field="content"),),
    )
    advice = Advice(
        body="文件存在。",
        refs=(Citation(step_id="read", field="content", label="文件内容"),),
    )
    app, propose = _app(tmp_path, plan, advice)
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
    delivered = [e for e in events if e.type is EventType.ADVICE_DELIVERED]
    assert len(delivered) == 1


@pytest.mark.parametrize("omitted", [0, 2])
def test_evidence_bundle_truncates_observations_and_counts_omitted(
    tmp_path: Path, omitted: int
) -> None:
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
    app, _ = _app(
        tmp_path,
        plan,
        Advice(body="只给框架。"),
    )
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
    assert bundle.items[-1].artifact_ids == (f"art-{count - 1}",)
    assert bundle.items[-1].seq > 0
    # failed 步也进证据（partial 需要它）。
    if omitted == 0:
        assert bundle.items[0].status == "failed"


def test_failed_run_with_pending_downstream_does_not_compose(tmp_path: Path) -> None:
    """C4-01 探针：a passed / b failed / c pending -> 不算 settled，不合成。"""
    plan = Plan(
        steps=(
            Step(
                id="a",
                tool="fs.read",
                args={"path": "doc.md"},
                verify=Verify("len(content) > 0", needs=("content",)),
            ),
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
    advice = Advice(body="只给框架。", refs=(Citation("a", "content", label="文件内容"),))
    app, propose = _app(tmp_path, plan, advice)
    try:
        out = app.session.handle_turn("先看文件再判断")
        events = app.store.read()
        run = next(iter(app.world.runs.values()))
        statuses = {step_id: state.status for step_id, state in run.steps.items()}
    finally:
        app.close()

    assert statuses == {"a": "passed", "b": "failed", "c": "pending"}
    assert propose.calls == [], "还有 pending 步时 E19 不合成"
    # 收尾投递（D-042 / R2）不是"建议"：失败的 run 只投一条 mode=report 的复述，
    # 绝不合成 advice、也不过 gate。判据按 mode 区分，不按事件类型一刀切。
    modes = [e.payload.get("mode") for e in events if e.type is EventType.ADVICE_DELIVERED]
    assert modes in ([], ["report"]), f"失败 run 不该合成建议：{modes}"
    assert not [e for e in events if e.type is EventType.GATE_CHECKED]
    # run 仍按普通失败路径收尾，不回建议。
    assert out.status == "answered"
    assert out.result is not None and out.result.verdict.value == "failed"


# --------------------------------------------------------------------------- #
# D-056：MCP 嵌套载荷的引用解析（步骤级粗粒度）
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


def test_gather_citation_into_nested_mcp_payload_resolves(tmp_path: Path) -> None:
    """决定性用例（D-056）：模型引用 MCP 嵌套载荷的字段路径（data.item[0].thscode）
    必须解析成功——引用粒度是步骤级（步骤真实存在、已通过、有非空观测），
    字段路径只是给人看的来源标注，不参与判定。"""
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
    advice = Advice(
        body="查询到目标标的：兖矿能源（600188.SH）。",
        refs=(Citation(step_id="step_1", field="data.item[0].thscode", label="标的检索"),),
    )
    app, propose = _app(tmp_path, plan, advice)
    app.registry.add(
        _MCP_META_SPEC,
        lambda args, workspace, timeout: ToolResult(
            ok=True,
            data={"data": {"item": [{"thscode": "600188.SH", "name": "兖矿能源"}]}},
        ),
    )
    try:
        app.session.handle_turn("查一下兖矿能源")
        events = app.store.read()
    finally:
        app.close()

    gate = [e for e in events if e.type is EventType.GATE_CHECKED][-1]
    assert gate.payload["pass"] is True, (
        f"MCP 嵌套载荷的步骤级引用必须解析成功：{json.dumps(gate.payload.get('violations'), ensure_ascii=False)[:200]}"
    )
    delivered = [e for e in events if e.type is EventType.ADVICE_DELIVERED][-1]
    assert delivered.payload["delivery"]["regime"] == "grounded"
    assert delivered.payload["fallback"]["bool"] is False


def test_citation_to_failed_step_is_still_unresolved(tmp_path: Path) -> None:
    """对照：引用一个不存在的步骤——步骤级核对照样拒（grounded 模式下）。"""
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
    advice = Advice(
        body="查询到目标标的：兖矿能源（600188.SH）。",
        refs=(Citation(step_id="step_9", field="data.item[0].thscode", label="不存在的步骤"),),
    )
    app, propose = _app(tmp_path, plan, advice)
    app.registry.add(
        _MCP_META_SPEC,
        lambda args, workspace, timeout: ToolResult(
            ok=True,
            data={"data": {"item": [{"thscode": "600188.SH"}]}},
        ),
    )
    try:
        app.session.handle_turn("查一下兖矿能源")
        events = app.store.read()
    finally:
        app.close()

    gate = [e for e in events if e.type is EventType.GATE_CHECKED][-1]
    assert gate.payload["pass"] is False, "引用不存在的步骤必须仍然被拒（步骤级核对的对照面）"
    assert any(v["code"] == "ADVICE_CITATION_UNRESOLVED" for v in gate.payload["violations"])


def test_citation_to_failed_step_is_unresolved(tmp_path: Path) -> None:
    """引用"存在但失败"的步骤（D-056 补口，评审发现）：证据包按 D-002 带失败步
    （partial 标记需要），但失败步骤不能作为 grounding 来源——它的 stderr/错误
    文本进入数字池等于拿不可信输出当证据。引用失败步 → citation_unresolved。"""
    plan = Plan(
        steps=(
            Step(
                id="good",
                tool="fs.read",
                args={"path": "doc.md"},
                verify=Verify("len(content) > 0", needs=("content",)),
            ),
            Step(
                id="bad",
                tool="fs.read",
                args={"path": "nope.md"},
                verify=Verify("ok", needs=("ok",)),
                required=False,
            ),
        ),
        then="advice",
        evidence_requires=(EvidenceReq(step_id="good", field="content"),),
    )
    advice = Advice(
        body="部分来源查询失败，其余见来源标注。",
        refs=(
            Citation(step_id="bad", field="stderr", label="失败来源"),
            Citation(step_id="good", field="content", label="文件内容"),
        ),
    )
    app, propose = _app(tmp_path, plan, advice)
    (app.root / "ws" / "doc.md").write_text("hello\n", encoding="utf-8")
    try:
        app.session.handle_turn("先取数再判断")
        events = app.store.read()
    finally:
        app.close()

    gate = [e for e in events if e.type is EventType.GATE_CHECKED][-1]
    assert gate.payload["pass"] is False, "引用失败步骤必须被拒（评审发现的 D-056 补口）"
    unresolved = [
        v["detail"] for v in gate.payload["violations"] if v["code"] == "ADVICE_CITATION_UNRESOLVED"
    ]
    assert any("bad" in detail for detail in unresolved), f"失败步的引用必须被判 unresolved：{unresolved}"
