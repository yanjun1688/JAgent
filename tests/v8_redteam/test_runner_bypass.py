"""D-001(d) / D-062：Session 被绕过时，Runner 仍不能被"没验证"骗成合同证据。

`Runner.start_and_run` 不调用 Planner 的草稿自检，也不应该再有一道 Session
计划门。绕过 Planner 直接喂计划时：

* `verify` 引用了工具合同里没有的后置条件 → Verifier fail-closed，run failed；
* `verify=None` → 只能记 execution_only（执行成功），**不得**冒充 contract；
* 有合同的工具被省略 verify 属于计划层违规（plancheck 拦截），Runner 不做
  第二次准入检查，但审计/事实块会把等级如实写出来。
"""

from __future__ import annotations

from jagent.contracts import EventType, Plan, Step, Verify

from .conftest import probe_tool


def test_runner_bypass_with_unknown_postcondition_still_fails(harness, make_runner) -> None:
    spec, fn, _calls = probe_tool(name="probe", data={"n": 1}, observations=("ok", "n"))
    runner = make_runner(harness, tools=[(spec, fn)])
    plan = Plan(steps=(Step(id="s0", tool="probe", verify=Verify("read_back_matches")),))

    outcome = runner.start_and_run(plan)

    assert outcome.status == "failed"
    assert "assertion" in outcome.reason
    assert harness.of_type(EventType.RUN_FAILED)
    assert not harness.of_type(EventType.RUN_COMPLETED)
    verified = harness.of_type(EventType.STEP_VERIFIED)
    assert verified and verified[-1].payload["result"] == "fail"
    assert verified[-1].payload["reason"].startswith("unknown_postcondition")
    assert verified[-1].payload["checks"] != []


def test_runner_bypass_without_verify_is_execution_only(harness, make_runner) -> None:
    """没有 verify 的步骤只算执行成功；这不是合同证据，UI/审计必须看得见。"""
    spec, fn, _calls = probe_tool(name="probe", data={"n": 1}, observations=("ok", "n"))
    runner = make_runner(harness, tools=[(spec, fn)])
    plan = Plan(steps=(Step(id="s0", tool="probe"),))

    outcome = runner.start_and_run(plan)

    assert outcome.status == "completed"
    verified = harness.of_type(EventType.STEP_VERIFIED)
    assert verified and verified[-1].payload["result"] == "pass"
    assert verified[-1].payload["verification"] == "execution_only"
    assert verified[-1].payload["checks"] == [], "execution_only 不伪造检查记录"
    assert outcome.result is not None
    assert outcome.result.execution_only_steps == 1
    assert outcome.result.verified_steps == 0
