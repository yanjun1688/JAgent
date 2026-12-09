"""D-062：没有合同后置条件 = execution_only，不是语义通过。

旧 D-001/G-09 的「没有断言即 fail-closed」已被 D-062 收窄：工具没有声明
后置条件时（MCP 等不透明工具），执行成功只能标 `execution_only`；工具声明了
后置条件却省略 verify 由 plancheck 拒绝（见 test_completion_verifiability）。

`checks` 是逐条后置条件的判定：没有合同就没有条目——不造一条假检查。
"""

from __future__ import annotations

from jagent.contracts import Step, StepOutcome
from jagent.harness.verify import Verifier


def test_step_without_contract_is_execution_only() -> None:
    step = Step(id="s1", tool="fs.read")
    outcome = StepOutcome(ok=True, observations={"content": "hello"})

    verdict = Verifier().verify(step, outcome)

    assert verdict.passed is True
    assert verdict.verification == "execution_only"
    # checks 是"逐条后置条件的判定"：没有合同就没有条目，不能造一条假检查
    assert verdict.checks == ()
