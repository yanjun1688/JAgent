"""run 时间线投影（前端重设计 P0）。

BDD：用户在左栏看到的，是一条"从发起请求到交付"的人话链；星图节点从同一条链
派生。前端不再解析 36 种事件，也不该自己拼故事。

1. 一次成功 run：五段都出现（受理/计划/执行/验收/交付），且至少一个星图节点；
2. 每步的状态取**最终**状态，不是转移次数（重跑不会把 passed 记成 2）；
3. 失败 run：交付段显示"失败"，失败步的状态是 bad。
"""

from __future__ import annotations

from jagent.contracts import IntentType, Plan, Step, Verify
from jagent.timeline import (
    build_timeline,
    step_statuses,
    timeline_nodes,
    verification_summary,
)
from jagent.wiring import BuildOptions, build_app
from tests.support import DraftPlanner, FixedRouter


def _plan(*, failing: bool = False) -> Plan:
    verify = Verify("observation_present", {"name": "stderr"}) if failing else Verify("observation_present")
    return Plan(steps=(Step(id="s1", tool="fs.read", args={"path": "a.txt"}, verify=verify),))


def _app(tmp_path, plan: Plan):
    (tmp_path / "ws").mkdir(parents=True, exist_ok=True)
    (tmp_path / "ws" / "a.txt").write_text("hello", encoding="utf-8")
    return build_app(
        tmp_path,
        options=BuildOptions(planner=DraftPlanner([plan]), router=FixedRouter(IntentType.EXECUTE)),
    )


def test_successful_run_has_all_five_phases_and_nodes(tmp_path) -> None:
    app = _app(tmp_path, _plan())
    try:
        out = app.session.handle_turn("读一下 a.txt")
        events = app.store.read()
        items = build_timeline(events, out.run_id or "")
        nodes = timeline_nodes(items)
        statuses = step_statuses(events, out.run_id or "")
    finally:
        app.close()

    phases = {item["phase"] for item in items}
    assert {"intake", "plan", "execute", "verify", "deliver"} <= phases
    assert len(nodes) >= 3, "至少：开始 / 计划冻结 / 步骤 / 报告"
    assert all("index" in node for node in nodes)
    assert statuses.get("s1") == "ok", "最终状态是 passed，不是转移次数"
    assert all(item["status"] != "live" for item in items), "历史 run 的节点不许永远闪"


def test_successful_run_delivery_node_comes_from_advice_delivered(tmp_path) -> None:
    """交付节点必须来自 advice.delivered，并带出最终解读，不是只靠 run.completed。"""
    app = _app(tmp_path, _plan())
    try:
        out = app.session.handle_turn("读一下 a.txt")
        items = build_timeline(app.store.read(), out.run_id or "")
    finally:
        app.close()

    deliveries = [item for item in items if item["title"] == "交付（report）"]
    assert len(deliveries) == 1
    assert deliveries[0]["phase"] == "deliver"
    assert deliveries[0]["detail"]


def test_failed_run_marks_the_step_and_the_delivery(tmp_path) -> None:
    app = _app(tmp_path, _plan(failing=True))
    try:
        out = app.session.handle_turn("读一下 a.txt")
        events = app.store.read()
        items = build_timeline(events, out.run_id or "")
        statuses = step_statuses(events, out.run_id or "")
    finally:
        app.close()

    assert any(item["status"] == "bad" for item in items)
    assert any(item["phase"] == "deliver" and item["title"] == "失败" for item in items)
    assert statuses.get("s1") == "bad"


def test_timeline_exposes_raw_tool_outputs_and_verification(tmp_path) -> None:
    """D-062：工具原始返回与验证等级都从同一条时间线给前端，不按工具写 renderer。"""
    app = _app(tmp_path, _plan())
    try:
        out = app.session.handle_turn("读一下 a.txt")
        events = app.store.read()
        items = build_timeline(events, out.run_id or "")
        summary = verification_summary(events, out.run_id or "")
    finally:
        app.close()

    finished = [item for item in items if item["step_id"] == "s1" and item["raw_outputs"]]
    assert finished, "step.finished 必须带原始观测给前端"
    assert finished[0]["raw_outputs"]["content"] == "hello"
    assert summary["contract"] == 1
    verified = [item for item in items if item["verification"]]
    assert verified and verified[0]["verification"] == "contract"


def test_timeline_never_leaks_other_runs(tmp_path) -> None:
    app = _app(tmp_path, _plan())
    try:
        first = app.session.handle_turn("读一下 a.txt")
        second = app.session.handle_turn("再读一下 a.txt")
        events = app.store.read()
        first_items = build_timeline(events, first.run_id or "")
        second_items = build_timeline(events, second.run_id or "")
    finally:
        app.close()

    assert first.run_id != second.run_id
    assert all(item["seq"] < 10**9 for item in first_items)
    assert max(item["seq"] for item in first_items) < min(item["seq"] for item in second_items)
