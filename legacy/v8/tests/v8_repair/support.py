"""P1a 修复切片（tests/v8_repair）的共用夹具。

只装配公开契约（contracts / wiring / registry），不复制生产逻辑：
一个计数 `probe` 工具 + 一份合同失败 / 一份修好后的计划（D-062 形状）。

合同用 `schema_valid`：工具要求回显的 `value` 必须是 2。`probe_plan` 传 1
（合同失败 → 触发修复），`fixed_plan` 传 2（合同通过 → run 完成）。
"""

from __future__ import annotations
from tests.support import with_tool

from jagent.wiring import BuildOptions
from typing import Any

from jagent.contracts import (
    Budget,
    Idempotency,
    Plan,
    PostconditionSpec,
    Provenance,
    SideEffect,
    Step,
    ToolResult,
    ToolSpec,
    Verify,
)
from jagent.wiring import build_app


def probe_plan(*, value: Any = 1) -> Plan:
    """单步 probe 计划：默认产出的 `value` 是 1，而合同要求 2（必然失败）。"""

    return Plan(
        steps=(
            Step(
                id="s1",
                tool="probe",
                args={"value": value, "expected": 2},
                verify=Verify("schema_valid"),
            ),
        )
    )


def fixed_plan(*, value: Any = 2) -> Plan:
    """把 args 改成满足合同的样子（模拟模型给的修订计划）。"""

    return Plan(
        steps=(
            Step(
                id="s1",
                tool="probe",
                args={"value": value, "expected": 2},
                verify=Verify("schema_valid"),
            ),
        )
    )


def add_probe(app: Any, *, stderr: str = "") -> list[dict[str, Any]]:
    """注册一个计数 probe 工具，返回它每次被调用时收到的 args。"""

    calls: list[dict[str, Any]] = []

    def fn(args: dict[str, Any], workspace: Any, timeout: float) -> ToolResult:
        calls.append(dict(args))
        # value 与 expected 都由计划决定；matches 是工具产出的观测，合同读它。
        expected = args.get("expected", 2)
        return ToolResult(
            ok=True,
            data={"value": args.get("value"), "matches": args.get("value") == expected},
            stderr=stderr,
        )

    with_tool(
        app,
        ToolSpec(
            name="probe",
            version="1",
            args_schema={"type": "object", "properties": {"value": {}, "expected": {}}},
            side_effect=SideEffect.NONE,
            idempotency=Idempotency.NATURAL,
            observations=("ok", "value", "matches"),
            observation_provenance={"value": Provenance.DATA, "matches": Provenance.DATA},
            observations_schema={
                "type": "object",
                "required": ["matches"],
                "properties": {"matches": {"const": True}},
            },
            postconditions=(PostconditionSpec("schema_valid"),),
            timeout_s=5.0,
        ),
        fn,
    )
    return calls


def build_probe_app(root: Any, *, repairer: Any, budget: Budget | None = None, stderr: str = ""):
    """build_app 的最低装配：显式 repairer + probe 工具。"""

    app = build_app(root, options=BuildOptions(repairer=repairer, budget=budget or Budget(max_repairs=2)))
    calls = add_probe(app, stderr=stderr)
    return app, calls
