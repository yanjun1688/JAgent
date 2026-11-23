"""B02 · 修复计划删步后，fold 投影必须跟着当前计划走。

D-019 规定 plan.amended 载完整新计划；删步是合法修复能力。旧 fold 只把新步
`setdefault` 进 run.steps、从不删旧步，导致幽灵 StepState 留下：完成判断、
建议资格、报告、API 都把已删步当成未完成。事件流水账不动，只裁投影。
"""

from __future__ import annotations

import dataclasses

from jagent.contracts import EventType, Plan, Step, plan_to_dict
from jagent.harness.fold import fold


def _seed(harness, plan: Plan) -> None:
    harness.writer.emit(
        EventType.RUN_STARTED,
        {"run_id": "r1", "kind": "execute", "env": {"git_commit": "t", "config_hash": "t"}},
        run_id="r1",
    )
    harness.writer.emit(
        EventType.PLAN_FROZEN,
        {"plan": plan_to_dict(plan), "plan_hash": plan.hash(), "version": plan.version},
        run_id="r1",
    )


def _amend(harness, plan: Plan, invalidated: list[str] | None = None) -> None:
    harness.writer.emit(
        EventType.PLAN_AMENDED,
        {
            "plan": plan_to_dict(plan),
            "plan_hash": plan.hash(),
            "version": plan.version,
            "reason": "assertion_repair",
            "invalidated": invalidated or [],
        },
        run_id="r1",
    )


def _two_step_plan() -> Plan:
    return Plan(
        steps=(
            Step(id="s1", tool="probe", verify=None),
            Step(id="s2", tool="probe", verify=None, depends_on=("s1",)),
        ),
        version=1,
    )


def test_amended_plan_prunes_dropped_step_and_keeps_retained_state(harness) -> None:
    """Given 冻结两步计划，When amend 只留 s1，Then 投影的步集合只剩 s1，
    且 s1 的原 StepState 对象（尝试次数/产物）不重建。"""

    plan = _two_step_plan()
    _seed(harness, plan)
    retained = harness.world.runs["r1"].steps["s1"]
    harness.world.runs["r1"].steps["s1"].attempts = 3

    _amend(harness, dataclasses.replace(plan, steps=(plan.steps[0],), version=2))

    run = harness.world.runs["r1"]
    assert set(run.steps) == {"s1"}
    assert run.steps["s1"] is retained
    assert run.steps["s1"].attempts == 3

    replayed = fold(harness.events())
    assert set(replayed.runs["r1"].steps) == {"s1"}
    assert replayed.fingerprint() == fold(harness.events()).fingerprint()


def test_dropped_step_state_change_cannot_resurrect_it(harness) -> None:
    """Given amend 删掉 s2 且 invalidated 含 s2，When Writer 展开状态变更事件，
    Then fold 不再把 s2 建回投影，只留 diagnostic。"""

    plan = _two_step_plan()
    _seed(harness, plan)
    harness.world.runs["r1"].steps["s2"].status = "passed"

    _amend(harness, dataclasses.replace(plan, steps=(plan.steps[0],), version=2), invalidated=["s2"])
    harness.writer.emit(
        EventType.STEP_STATE_CHANGED,
        {"step_id": "s2", "from": "passed", "to": "stale", "reason": "late:test"},
        run_id="r1",
        step_id="s2",
    )

    assert set(harness.world.runs["r1"].steps) == {"s1"}
    assert any("s2" in line for line in harness.world.diagnostics), "被忽略的删步事件应留 diagnostic"


def test_readding_a_dropped_step_id_gets_fresh_pending_state(harness) -> None:
    """Given s2 已被删，When 后续 amend 又把 s2 加回来，Then 它是全新 PENDING，
    不继承删掉前的 passed/attempts。"""

    plan = _two_step_plan()
    _seed(harness, plan)
    harness.world.runs["r1"].steps["s2"].status = "passed"
    harness.world.runs["r1"].steps["s2"].attempts = 7

    _amend(harness, dataclasses.replace(plan, steps=(plan.steps[0],), version=2))
    _amend(harness, dataclasses.replace(plan, version=3))

    state = harness.world.runs["r1"].steps["s2"]
    assert state.status == "pending"
    assert state.attempts == 0
