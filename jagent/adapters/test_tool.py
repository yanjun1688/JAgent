"""test.run 工具（实验）：把"跑测试"做成一个复合工具。

设计边界（这是本次实验要验证的东西）：

* **它是一个工具，不是第二条执行环**：agent 调它一次，它内部完成
  「变量绑定 → 调被测系统 → 求断言 → 写报告」，不参与 kernel 的逐步判定。
* **工具合同只证明"跑了"**：``postconditions=()`` → execution_only。
  测试结论（passed / failed）是**报告里的事实**，不是合同后置条件——不冒充 I10。
* **只跑只读计划**：含写步骤的计划需要计划级批准，本工具明确拒绝
  （``write_plan_unsupported``），不偷偷放行。
* **复用确定性执行器**：内部调用 ``testplatform.runner.run_plan``，零模型调用。
* **报告即产物**：返回结构化 data；executor 会把它写成 artifact，
  观测只保留有界摘要（观测预算与其它工具一致）。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import httpx

from ..contracts import Idempotency, Provenance, SideEffect, ToolResult, ToolSpec
from ..harness.registry import ToolBundle, ToolFn

TEST_TOOL_NAME = "test.run"

_TEST_RUN_SPEC = ToolSpec(
    name=TEST_TOOL_NAME,
    version="1",
    args_schema={
        "type": "object",
        "properties": {
            "plan_id": {
                "type": "string",
                "description": "已批准的只读测试计划 id（TestPlan，数据根 testplatform/plans）",
            },
        },
        "required": ["plan_id"],
    },
    side_effect=SideEffect.NONE,
    idempotency=Idempotency.NATURAL,
    error_codes=(
        "invalid_args",
        "not_found",
        "plan_not_approved",
        "write_plan_unsupported",
        "tool_exception",
    ),
    timeout_s=600.0,
    readonly=True,
    description=(
        "Run one approved READ-ONLY test plan against its bound environment and return a "
        "structured report: overall verdict (passed/failed), per-assertion results, and the "
        "test_run id. Deterministic — no model is called. Plans that contain write steps are "
        "refused until plan-level write approval exists; this tool never bypasses approval. "
        "The tool contract only proves the run happened; the test verdict lives in the report."
    ),
    observations=("ok", "plan_id", "test_run_id", "status_verdict", "summary", "report"),
    observation_provenance={
        "ok": Provenance.SELF_REPORTED,
        "plan_id": Provenance.DATA,
        "test_run_id": Provenance.DATA,
        "status_verdict": Provenance.DATA,
        "summary": Provenance.DATA,
        "report": Provenance.DATA,
    },
    # 不把"测试通过"写成合同后置条件：合同只证明执行，判定在报告里。
    postconditions=(),
)


def test_run_bundles(root: str | Path, *, transport: httpx.BaseTransport | None = None) -> list[ToolBundle]:
    """装配 test.run（``transport`` 是测试注入点，生产不传）。"""
    return [ToolBundle(_TEST_RUN_SPEC, _test_run_fn(Path(root), transport))]


# pytest 会把导入到测试模块里的 ``test_*`` 函数当用例收集；这是一条工厂函数。
test_run_bundles.__test__ = False  # type: ignore[attr-defined]


def _test_run_fn(root: Path, transport: httpx.BaseTransport | None) -> ToolFn:
    def run(args: dict[str, Any], workspace: Any, timeout: float) -> ToolResult:
        plan_id = str(args.get("plan_id") or "").strip()
        if not plan_id:
            return ToolResult(ok=False, error_code="invalid_args", error_message="plan_id 不能为空。")

        # 懒导入：适配层只在被调用时接触产品层，模块加载期不建立反向依赖。
        from ..testplatform import plans as plan_store
        from ..testplatform import runner as test_runner

        try:
            plan = plan_store.get_plan(root, plan_id)
        except Exception:  # noqa: BLE001 - PlanError 是值错误；对外统一 not_found
            return ToolResult(ok=False, error_code="not_found", error_message=f"没有找到测试计划 {plan_id}。")
        if plan.get("status") != "approved":
            return ToolResult(
                ok=False,
                error_code="plan_not_approved",
                error_message="测试计划还没有批准；先在检查项页批准，再跑。",
            )
        if plan_store.has_write_steps(plan):
            return ToolResult(
                ok=False,
                error_code="write_plan_unsupported",
                error_message="这个计划含写请求；当前工具只跑只读计划（写操作需要计划级批准，尚未接入）。",
            )

        try:
            report = test_runner.run_plan(root, plan_id, approve_writes=False, transport=transport)
        except test_runner.TestPlatformError as exc:
            return ToolResult(ok=False, error_code=exc.code, error_message=str(exc))
        except Exception as exc:  # noqa: BLE001 - 工具异常收编成一条可记录的失败
            return ToolResult(
                ok=False,
                error_code="tool_exception",
                error_message=f"{type(exc).__name__}: {exc}",
            )

        raw_results = report.get("results")
        results: list[Any] = raw_results if isinstance(raw_results, list) else []
        total = 0
        passed = 0
        for result in results:
            if not isinstance(result, dict):
                continue
            assertions = result.get("assertions")
            rows = assertions if isinstance(assertions, list) else []
            total += len(rows)
            passed += sum(1 for row in rows if isinstance(row, dict) and row.get("status") == "passed")
        return ToolResult(
            ok=True,
            data={
                "plan_id": plan_id,
                "test_run_id": str(report.get("test_run_id") or ""),
                "status_verdict": str(report.get("status") or ""),
                "summary": f"{passed}/{total} 条断言通过",
                "report": {
                    "env_id": str(report.get("env_id") or ""),
                    "results": results,
                },
            },
        )

    return run


__all__ = ["TEST_TOOL_NAME", "test_run_bundles"]
