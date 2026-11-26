"""D-062：新工具只加 ToolSpec 数据 + handler，不改 harness 验证代码。

这条测试就是"新增一个工具"的最小样本：不 import/修改 `jagent/` 的任何实现，
只用 contracts 数据、plancheck、Verifier 的公开面。它同时钉住：

* `Verify` 没有 `expr` 字段（表达式求值已删除）；
* 合同后置条件从 ToolSpec 数据里来，参数有默认值，Planner 只选 id；
* 没有合同声明的工具只能 execution_only，不能伪造 contract。
"""

from __future__ import annotations
from tests.support import with_tool

from dataclasses import fields, replace

from jagent.contracts import (
    Plan,
    PostconditionSpec,
    Provenance,
    Step,
    StepOutcome,
    ToolResult,
    ToolSpec,
    VerificationKind,
    Verify,
)
from jagent.harness.plancheck import check_plan
from jagent.harness.registry import ToolRegistry
from jagent.harness.verify import Verifier


def _tool_spec() -> ToolSpec:
    return ToolSpec(
        name="demo.lookup",
        version="1",
        args_schema={"type": "object", "properties": {"key": {"type": "string"}}},
        observations=("ok", "value"),
        observation_provenance={"value": Provenance.DATA},
        postconditions=(PostconditionSpec("observation_present", {"name": "value"}),),
    )


def test_verify_has_no_expression_surface() -> None:
    assert {item.name for item in fields(Verify)} == {"postcondition", "params", "needs"}


def test_new_tool_is_only_data_and_a_handler() -> None:
    spec = _tool_spec()
    registry = ToolRegistry()

    def handler(args, workspace, timeout):
        return ToolResult(ok=True, data={"value": args.get("key")})

    registry = with_tool(registry, spec, handler)
    step = Step(id="s1", tool="demo.lookup", args={"key": "abc"}, verify=Verify("observation_present"))

    assert check_plan(Plan(steps=(step,)), {"demo.lookup": spec}) == []
    assert registry.get("demo.lookup") is spec
    result = handler({"key": "abc"}, None, 5)
    assert result.ok is True


def test_contract_is_selected_by_id_and_defaults_are_data() -> None:
    spec = _tool_spec()
    step = Step(id="s1", tool="demo.lookup", args={"key": "abc"}, verify=Verify("observation_present"))
    verdict = Verifier().verify(step, StepOutcome(ok=True, observations={"value": "abc"}), spec)

    assert verdict.passed is True
    assert verdict.verification == VerificationKind.CONTRACT.value
    assert verdict.postcondition == "observation_present"


def test_tool_without_contract_can_only_be_execution_only() -> None:
    spec = replace(_tool_spec(), postconditions=(), observations_schema=None, read_back=None)
    step = Step(id="s1", tool="demo.lookup", args={"key": "abc"})
    verdict = Verifier().verify(step, StepOutcome(ok=True, observations={"value": "abc"}), spec)

    assert verdict.passed is True
    assert verdict.verification == VerificationKind.EXECUTION_ONLY.value
    assert verdict.checks == ()
