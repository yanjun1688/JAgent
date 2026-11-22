"""JAgent v8 · 结果渲染（Reporter，D-062）。

模板渲染，不调模型：同一 World 渲染两次必须得到同一个 Result。
措辞可以变，事实不能变——每个字段都只能来自 RunState，不做推断、不补装饰。

D-062 起 `run.completed` 只表示**执行完成**：所有步骤到达终态、没有硬失败；
它不表示"用户请求在语义上被满足"。摘要必须把合同证据与仅执行成功分开写，
不允许用一句"已完成"把执行成功冒充成语义正确。
"""

from __future__ import annotations

from ..contracts import Result, RunVerdict, StepReport, VerificationKind
from .fold import RunState, StepState


def _verdict_of(status: str) -> RunVerdict:
    if status == "completed":
        return RunVerdict.COMPLETED
    if status == "failed":
        return RunVerdict.FAILED
    # planning / running / waiting_human / cancelled 都不是「完成」，
    # 对投递方一律按取消处理：没有结果就是没有结果。
    return RunVerdict.CANCELLED


def _failure_tag(step: StepState) -> str:
    """失败步骤的短标签：分类优先，其次错误码；都没有就不加括号。"""
    return step.failure_class or step.error_code or ""


def _verification_counts(states: list[StepState]) -> tuple[int, int]:
    contract = sum(1 for state in states if state.verification == VerificationKind.CONTRACT)
    execution_only = sum(1 for state in states if state.verification == VerificationKind.EXECUTION_ONLY)
    return contract, execution_only


class Reporter:
    """把 RunState 投影成可投递的 Result。纯函数式：不写事件、不改状态。"""

    def render(self, run: RunState, *, generated_by: str = "template", status_override: str | None = None) -> Result:
        """`status_override` 用于「先出报告、后写终态事件」的顺序：
        报告里的 verdict 必须反映这次运行将要落定的结论，而不是此刻还没翻的状态。"""
        status = status_override or run.status
        states = run.step_list()

        steps = tuple(
            StepReport(
                id=step.id,
                status=step.status,
                verification=step.verification or VerificationKind.NOT_APPLICABLE.value,
                postcondition=step.postcondition,
                artifact_refs=tuple(step.artifact_refs),
                checks=tuple(step.checks),
                evidence_seqs=tuple(step.evidence_seqs),
            )
            for step in states
        )

        passed = [s for s in states if s.status == "passed"]
        failed = [s for s in states if s.status == "failed"]
        contract, execution_only = _verification_counts(states)

        if status == "completed":
            # D-062：这是执行完成，不是语义完成。两个计数必须同时出现。
            summary = (
                f"执行完成：{len(passed)}/{len(states)} 步；{contract} 步有合同证据，{execution_only} 步仅执行成功。"
            )
        else:
            summary = f"{len(passed)}/{len(states)} 步通过"
            if failed:
                detail = "、".join(f"{s.id}（{_failure_tag(s)}）" if _failure_tag(s) else s.id for s in failed)
                summary += f"；失败：{detail}"
            elif run.fail_reason and status == "failed":
                summary += f"；失败：{run.fail_reason}"

        return Result(
            run_id=run.run_id,
            verdict=_verdict_of(status),
            steps=steps,
            summary=summary,
            remaining_plan=tuple(s.id for s in states if s.status != "passed"),
            budget_used=dict(run.budget),
            generated_by=generated_by,
            verified_steps=contract,
            execution_only_steps=execution_only,
        )
