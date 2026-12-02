"""运行台视图投影：一次 turn 的环 / 步骤 / 事件流 / 部件活跃度。

把前端需要的判断全部收在这里：环的计数、步骤行、审批态、活跃部件。前端
只渲染，*不*自己做 join，也不解析事件——否则同一件事会有第二套算法。

纯派生：读事件流与 run 投影，不写事件、不调模型、不改状态。
"""

from __future__ import annotations

from typing import Any

from .contracts import Event, EventType, StepStatus
from .flow import PHASE_LABEL, PHASES, component_ids, flow_rows, goal_of, turn_window
from .harness.fold import RunState

#: 结算态：这些步骤不再欠账。
SETTLED: frozenset[str] = frozenset({StepStatus.PASSED.value, StepStatus.FAILED.value, StepStatus.SKIPPED.value})

_APPROVAL_LABEL = {
    "approved": "已确认",
    "pending": "待确认",
    "rejected": "已拒绝",
    "waiting": "未请求",
    "not_required": "免确认",
}

_ARG_ORDER = ("command", "file", "path", "url", "query", "text", "repo", "skill", "name")


def _clip(text: str, limit: int = 64) -> str:
    collapsed = " ".join(text.split())
    return collapsed if len(collapsed) <= limit else collapsed[: limit - 1] + "…"


def _primary_arg(args: Any) -> str:
    """工具主参数：只抄 args 里的值，不命名业务动作。"""

    if not isinstance(args, dict) or not args:
        return ""
    method = args.get("method")
    path = args.get("path") or args.get("url")
    if isinstance(method, str) and method and isinstance(path, str) and path:
        return _clip(f"{method} {path}")
    for key in _ARG_ORDER:
        value = args.get(key)
        if isinstance(value, str) and value.strip():
            return _clip(value.strip())
    for value in args.values():
        if isinstance(value, str) and value.strip():
            return _clip(value.strip())
    return ""


def _approval_state(step: Any, state: Any, pending_gate: str | None) -> str:
    if not getattr(step, "gated", False):
        return "not_required"
    if state is None:
        return "waiting" if pending_gate != step.id else "pending"
    if state.rejected_by_human:
        return "rejected"
    if state.approved_hash or state.started_seq > 0:
        return "approved"
    if pending_gate == step.id:
        return "pending"
    return "waiting"


def _enum_text(value: Any) -> str:
    """事件投影里 status 可能是 StrEnum，也可能是裸字符串（fold 原样存转移值）。"""

    return value.value if hasattr(value, "value") else str(value)


def _step_row(step: Any, state: Any, pending_gate: str | None) -> dict[str, Any]:
    status = _enum_text(state.status) if state is not None else StepStatus.PENDING.value
    verification = _enum_text(state.verification) if state is not None else "not_applicable"
    return {
        "id": step.id,
        "tool": getattr(step, "tool", ""),
        "arg": _primary_arg(getattr(step, "args", {})),
        "gated": bool(getattr(step, "gated", False)),
        "required": bool(getattr(step, "required", True)),
        "status": status,
        "verification": verification,
        "attempts": state.attempts if state is not None else 0,
        "dispatched": bool(state is not None and state.started_seq > 0),
        "finished": bool(state is not None and state.finished_seq > 0),
        "verified": bool(state is not None and state.verified_seq > 0),
        "approval": _approval_state(step, state, pending_gate),
        "error_code": (state.error_code or "") if state is not None else "",
    }


def step_rows(run: RunState) -> list[dict[str, Any]]:
    """步骤表：计划顺序优先；没有计划时退回 run 里已有的步。"""

    pending_gate = None
    if isinstance(run.approval, dict):
        value = run.approval.get("step_id")
        pending_gate = value if isinstance(value, str) else None

    rows: list[dict[str, Any]] = []
    if run.plan is not None:
        for step in run.plan.steps:
            rows.append(_step_row(step, run.steps.get(step.id), pending_gate))
        return rows

    for step_id, state in run.steps.items():
        rows.append(
            {
                "id": step_id,
                "tool": "",
                "arg": "",
                "gated": False,
                "required": True,
                "status": _enum_text(state.status),
                "verification": _enum_text(state.verification),
                "attempts": state.attempts,
                "dispatched": state.started_seq > 0,
                "finished": state.finished_seq > 0,
                "verified": state.verified_seq > 0,
                "approval": "not_required",
                "error_code": state.error_code or "",
            }
        )
    return rows


def _started_at(window: list[Event]) -> float:
    for event in window:
        if event.type is EventType.RUN_STARTED:
            return event.at
    return window[0].at if window else 0.0


def console_view(events: list[Event], run: RunState) -> dict[str, Any]:
    """一次轮询的完整视图（原子快照：环、步骤、流、活跃度来自同一批事件）。"""

    window = turn_window(events, run.run_id)
    rows = flow_rows(window)
    counts: dict[str, int] = dict.fromkeys(PHASES, 0)
    for row in rows:
        counts[row["phase"]] += 1
    active = rows[-1]["phase"] if rows else "intake"

    steps = step_rows(run)
    settled = sum(1 for row in steps if row["status"] in SETTLED)
    total = len(steps)
    pending_approvals = 1 if run.approval else 0
    started_at = _started_at(window)
    duration_s = round(rows[-1]["at"] - started_at, 3) if rows else 0.0

    activity: dict[str, dict[str, Any]] = {}
    for row in rows:
        for component_id in (row["src"], row["dst"]):
            if component_id in component_ids:
                activity[component_id] = {
                    "seq": row["seq"],
                    "at": row["at"],
                    "tone": row["tone"],
                    "phase": row["phase"],
                }

    other_components = sorted(({row["src"] for row in rows} | {row["dst"] for row in rows}) - component_ids)

    result = run.result
    return {
        "run_id": run.run_id,
        #: 这次 run 所属会话：对话页用它在深链/刷新时把历史消息接回来。
        "session_id": window[0].session_id if window else None,
        "goal": goal_of(window),
        "started_at": started_at,
        "last_at": rows[-1]["at"] if rows else 0.0,
        "approval_labels": dict(_APPROVAL_LABEL),
        "loop": {
            "phases": [
                {
                    "id": phase,
                    "label": PHASE_LABEL[phase],
                    "count": counts[phase],
                    "active": phase == active,
                }
                for phase in PHASES
            ],
            "events": len(rows),
            "round": settled,
            "settled": settled,
            "total": total,
            "debt": max(0, total - settled) + pending_approvals,
            "duration_s": duration_s,
            "status": _enum_text(run.status),
        },
        "steps": steps,
        "flow": {
            "rows": rows,
            "folded": sum(1 for row in rows if not row["key"]),
        },
        "activity": activity,
        "terminal": {
            "status": _enum_text(run.status),
            "summary": result.summary if result is not None else "",
            "verdict": _enum_text(result.verdict) if result is not None else "",
        },
        "unmapped_components": other_components,
        "empty": not rows,
    }


__all__ = ["SETTLED", "console_view", "step_rows"]
