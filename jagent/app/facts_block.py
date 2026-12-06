"""事实块：一次回答里**由代码写**的那一半（thin-delivery wave）。

分工只有一句话：**事实由代码写，解读由模型写**。

- 事实块回答「做了什么、结果是什么、成没成」——它是投影的纯函数，模型碰不到；
- 模型只写解读，解读不参与判定、不进下一轮事实输入、也不被逐字检查。

所以这里不引入任何新事件、不引入新存储：`RunState` + `Result` 已经在手里，
本模块只负责把它们排版成人能读的几行。
"""

from __future__ import annotations

from ..contracts import Result, RunVerdict, StepStatus, VerificationKind
from ..harness.fold import RunState, StepState

#: 步骤状态 → 人话。缺省值不在这里编造：未知状态原样显示。
_STATUS_LABELS: dict[str, str] = {
    StepStatus.PASSED: "通过",
    StepStatus.FAILED: "失败",
    StepStatus.SKIPPED: "跳过",
    StepStatus.STALE: "已失效",
    StepStatus.RUNNING: "执行中",
    StepStatus.PENDING: "未执行",
}

_VERDICT_LABELS: dict[RunVerdict, str] = {
    RunVerdict.COMPLETED: "执行完成",
    RunVerdict.FAILED: "失败",
    RunVerdict.CANCELLED: "已取消",
}

#: D-062：每一步的验证等级标签（中性、不冒充语义正确）。
_VERIFICATION_LABELS: dict[str, str] = {
    VerificationKind.CONTRACT.value: "合同证据",
    VerificationKind.EXECUTION_ONLY.value: "仅执行成功",
    VerificationKind.NOT_APPLICABLE.value: "未执行",
}

#: 工具报告里的测试结论（test.run）：执行完成不等于通过，所以单列一行。
_TEST_VERDICT_LABELS: dict[str, str] = {"passed": "通过", "failed": "未通过"}

#: 观测里优先展示的键（顺序即优先级）：这些是"用户想看的输出"。
_PREFERRED_KEYS = ("stdout", "stderr", "content", "data")

#: 不算"输出"的键：它们是状态位，单独排版。
_META_KEYS = frozenset({"ok", "exit_code", "completion_matched"})


def _clip(value: object, limit: int) -> str:
    """单行化 + 截断：事实块要短，长输出留给产物库。"""

    text = " ".join(str(value).split())
    if len(text) <= limit:
        return text
    return text[:limit].rstrip() + "…（截断）"


def _value_lines(state: StepState, limit: int) -> list[str]:
    """这一步值得看的输出：优先 stdout/stderr/content/data，否则取第一个非空值。"""

    observations = dict(state.observations or {})
    lines: list[str] = []
    for key in _PREFERRED_KEYS:
        value = observations.get(key)
        if value in (None, ""):
            continue
        lines.append(f"   {key}: {_clip(value, limit)}")
    if lines:
        return lines
    for key, value in observations.items():
        if key in _META_KEYS or value in (None, ""):
            continue
        lines.append(f"   {key}: {_clip(value, limit)}")
        break
    return lines


def _step_lines(index: int, state: StepState, tool: str, limit: int) -> list[str]:
    """一步的事实：谁、干了什么、结果、为什么失败。"""

    status = _STATUS_LABELS.get(state.status, str(state.status))
    head = f"{index}. {state.id}"
    if tool:
        head += f" · {tool}"
    head += f" · {status}"
    label = _VERIFICATION_LABELS.get(state.verification or VerificationKind.NOT_APPLICABLE)
    if label:
        head += f" · {label}"
    head += f"（第 {state.attempts} 次尝试）" if state.attempts > 1 else ""
    lines = [head]

    exit_code = (state.observations or {}).get("exit_code")
    if exit_code not in (None, ""):
        lines.append(f"   退出码: {exit_code}")
    test_verdict = (state.observations or {}).get("status_verdict")
    if test_verdict in _TEST_VERDICT_LABELS:
        line = f"   测试结论: {_TEST_VERDICT_LABELS[str(test_verdict)]}"
        summary = str((state.observations or {}).get("summary") or "")
        if summary:
            line += f" · {_clip(summary, limit)}"
        lines.append(line)
    lines.extend(_value_lines(state, limit))
    if state.artifact_refs:
        lines.append(f"   产物: {len(state.artifact_refs)} 件")
    if state.error_code:
        lines.append(f"   错误码: {state.error_code}")
    if state.verified_reason and state.status != StepStatus.PASSED:
        lines.append(f"   判定: {_clip(state.verified_reason, limit)}")
    return lines


def render_facts(
    run: RunState,
    result: Result,
    *,
    max_steps: int = 12,
    value_chars: int = 400,
) -> str:
    """把一次 run 的执行事实排成事实块（纯函数，无模型文本）。

    ``result`` 只用于取判定与通过步数——它的 ``summary`` 是模板文本，
    且**不得**进入事实块（事实块里只有事实，没有措辞）。
    """

    plan_steps = run.plan.by_id() if run.plan is not None else {}
    states = run.step_list()
    shown = states[:max_steps]

    lines: list[str] = ["【事实】"]
    for index, state in enumerate(shown, start=1):
        step = plan_steps.get(state.id)
        lines.extend(_step_lines(index, state, getattr(step, "tool", "") or "", value_chars))

    hidden = len(states) - len(shown)
    if hidden > 0:
        lines.append(f"…（还有 {hidden} 步未显示）")

    passed = sum(1 for state in states if state.status == StepStatus.PASSED)
    contract = sum(1 for state in states if state.verification == VerificationKind.CONTRACT)
    execution_only = sum(1 for state in states if state.verification == VerificationKind.EXECUTION_ONLY)
    verdict = _VERDICT_LABELS.get(result.verdict, str(result.verdict.value))
    lines.append(
        f"结论：{passed}/{len(states)} 步通过 · {verdict}（{result.verdict.value}）"
        f"；{contract} 步有合同证据，{execution_only} 步仅执行成功"
    )
    if run.fail_reason:
        lines.append(f"失败原因：{_clip(run.fail_reason, value_chars)}")
    tests = [
        (str((state.observations or {}).get("status_verdict")), str((state.observations or {}).get("summary") or ""))
        for state in states
        if (state.observations or {}).get("status_verdict") in _TEST_VERDICT_LABELS
    ]
    if tests:
        overall = "未通过" if any(verdict == "failed" for verdict, _ in tests) else "通过"
        detail = "；".join(summary for _, summary in tests if summary)
        suffix = f" · {detail}" if detail else ""
        lines.append(f"测试结论：{overall}{suffix}（执行完成不等于通过）")
    return "\n".join(lines)
