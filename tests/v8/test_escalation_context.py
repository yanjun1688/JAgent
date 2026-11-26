"""O-D（2026-11-21）：策略拒绝升级人工时，上下文必须注明"重跑无效"。

链路：gated 步骤 → 闸门批准 → 确定性失败 → 模型声明 on_fail=ask_user →
升级人工。策略拒绝类（sandbox_denied / protected_target / invalid_args）
的升级 = 批准一个注定同样失败的重跑——上下文必须诚实注明，让人把点击
留给"拒绝终止 / 修改方案"。环境类错误（permission_denied，人能修）不带
这个警示——重跑可能成功。
"""

from __future__ import annotations
from tests.support import with_tool

from pathlib import Path

from jagent.contracts import (
    Idempotency,
    OnFail,
    Plan,
    SideEffect,
    Step,
    ToolResult,
    ToolSpec,
)
from jagent.wiring import build_app

_POLICY_TOOL_SPEC = ToolSpec(
    name="fragile.op",
    version="1",
    args_schema={"type": "object", "properties": {"path": {"type": "string"}}, "required": ["path"]},
    side_effect=SideEffect.REVERSIBLE,
    idempotency=Idempotency.NATURAL,
    error_codes=("permission_denied", "invalid_args"),
    timeout_s=10.0,
    readonly=False,
    description="测试用：可注入失败的工具。",
    observations=("ok",),
)


def _register_fragile_tool(app, error_code: str) -> list[dict]:
    calls: list[dict] = []

    def fragile(args: dict, workspace: Path, timeout: float) -> ToolResult:
        calls.append(dict(args))
        return ToolResult(ok=False, error_code=error_code, error_message="injected failure")

    with_tool(app, _POLICY_TOOL_SPEC, fragile)
    return calls


def test_policy_rejection_escalation_context_warns_rerun_is_futile(tmp_path: Path) -> None:
    """沙箱拒绝（策略拒绝）升级人工：上下文必须含"重跑不会生效"。"""
    app = build_app(tmp_path)
    calls = _register_fragile_tool(app, "sandbox_denied")
    plan = Plan(
        steps=(
            Step(
                id="s1",
                tool="fragile.op",
                args={"path": "x.bin"},
                verify=None,
                gated=True,
                on_fail=OnFail.ASK_USER,
            ),
        )
    )

    gated = app.runner.start_and_run(plan)
    assert gated.status == "waiting_human", "gated 步骤先过闸门审批"
    resumed = app.session.resume_run(gated.run_id, "approve")

    assert resumed.status == "waiting_human", "策略拒绝后按 ask_user 升级人工"
    assert len(calls) == 1, "升级不是重跑：工具只执行过一次"

    pending = app.human.pending(gated.run_id)
    assert pending is not None
    context = pending["context"]
    assert "sandbox_denied" in context
    assert "重跑不会生效" in context, "策略拒绝的升级必须注明批准=重跑=无效"
    app.close()


def test_environment_failure_escalation_has_no_futile_rerun_warning(tmp_path: Path) -> None:
    """环境类错误（permission_denied）人能修——重跑可能成功，上下文不得带警示。"""
    app = build_app(tmp_path)
    _register_fragile_tool(app, "permission_denied")
    plan = Plan(
        steps=(
            Step(
                id="s1",
                tool="fragile.op",
                args={"path": "locked.bin"},
                verify=None,
                gated=True,
                on_fail=OnFail.ASK_USER,
            ),
        )
    )

    gated = app.runner.start_and_run(plan)
    assert gated.status == "waiting_human"
    resumed = app.session.resume_run(gated.run_id, "approve")
    assert resumed.status == "waiting_human"

    pending = app.human.pending(gated.run_id)
    assert pending is not None
    assert "permission_denied" in pending["context"]
    assert "重跑不会生效" not in pending["context"], "人能修的环境错误不在策略拒绝清单里"
    app.close()


def test_diagnosed_step_does_not_leak_across_runs(tmp_path: Path) -> None:
    """同一个 Runner 跑第二个 run 时，同名步骤仍须独立升级人工。"""
    app = build_app(tmp_path)
    _register_fragile_tool(app, "permission_denied")
    plan = Plan(
        steps=(
            Step(
                id="s1",
                tool="fragile.op",
                args={"path": "locked.bin"},
                verify=None,
                gated=True,
                on_fail=OnFail.ASK_USER,
            ),
        )
    )

    first = app.runner.start_and_run(plan)
    app.session.resume_run(first.run_id, "approve")
    assert app.human.pending(first.run_id) is not None

    second = app.runner.start_and_run(plan)
    app.session.resume_run(second.run_id, "approve")
    assert app.human.pending(second.run_id) is not None, "第二个 run 的同名步骤被第一个 run 的诊断记录吞掉了"
    app.close()
