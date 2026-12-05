"""run 时间线投影（前端重设计 P0）：把事件折叠成"人话的一条链"。

前端不该解析 36 种事件——那是信息噪音的根源。这里只做一件事：把一次 run 的
事件投影成有顺序的条目，每条带阶段、标题、正文、状态、以及"是否是一个星图节点"。

纯派生：不写事件、不调模型、不改状态。
"""

from __future__ import annotations

import json
from typing import Any, Iterable

from .contracts import (
    Event,
    EventType,
    RunStatus,
    StepStatus,
    VerificationKind,
    is_legal_transition,
    payload_run_id,
    payload_run_ref,
)

#: 五段分区（左侧星图的背景区域）。
PHASES = ("intake", "plan", "execute", "verify", "deliver")

_PHASE_LABEL = {
    "intake": "受理",
    "plan": "计划",
    "execute": "执行",
    "verify": "验收",
    "deliver": "交付",
}

_STATUS_TONE: dict[str, str] = {
    StepStatus.PASSED: "ok",
    StepStatus.FAILED: "bad",
    StepStatus.SKIPPED: "skip",
    StepStatus.STALE: "warn",
    StepStatus.RUNNING: "live",
    StepStatus.PENDING: "pending",
}

_MAX_DETAIL = 600
#: 原始返回在时间线里的单值上限。完整内容仍在事件流/产物库；这里只给默认展示。
_MAX_RAW_VALUE = 4000
_MAX_RAW_FIELDS = 16


def _clip(value: Any, limit: int = _MAX_DETAIL) -> str:
    text = " ".join(str(value or "").split())
    return text if len(text) <= limit else text[:limit].rstrip() + "…（截断）"


def _raw_text(value: Any) -> str:
    if isinstance(value, str):
        return value
    try:
        return json.dumps(value, ensure_ascii=False, default=str)
    except (TypeError, ValueError):
        return str(value)


def _raw_outputs(observations: Any) -> tuple[dict[str, str], bool]:
    """工具原始返回 → 通用展示载荷（默认截断；完整内容留在事件/产物）。"""
    if not isinstance(observations, dict):
        return {}, False
    outputs: dict[str, str] = {}
    truncated = False
    for name, value in list(observations.items())[:_MAX_RAW_FIELDS]:
        if value is None:
            continue
        text = _raw_text(value)
        if not text:
            continue
        if len(text) > _MAX_RAW_VALUE:
            text = text[:_MAX_RAW_VALUE] + "…（截断）"
            truncated = True
        outputs[str(name)] = text
    return outputs, truncated


def _item(
    event: Event,
    *,
    phase: str,
    title: str,
    detail: str = "",
    status: str = "ok",
    step_id: str | None = None,
    node: bool = False,
) -> dict[str, Any]:
    return {
        "seq": event.seq,
        "at": event.at,
        "phase": phase,
        "phase_label": _PHASE_LABEL[phase],
        "title": title,
        "detail": _clip(detail),
        "status": status,
        "step_id": step_id,
        "node": node,
        #: 工具原始返回（通用组件用）；非 step.finished 条目为 None。
        "raw_outputs": None,
        "raw_truncated": False,
        "verification": "",
    }


def _step_line(payload: dict[str, Any]) -> str:
    bits = [str(payload.get("step_id") or "?")]
    status = payload.get("status")
    if status:
        bits.append(str(status))
    if payload.get("error_code"):
        bits.append(str(payload["error_code"]))
    return " · ".join(bits)


def build_timeline(events: Iterable[Event], run_id: str) -> list[dict[str, Any]]:  # noqa: C901 - 事件→条目的分派表，拆开反而更难对照
    """把一次 run 的事件投影成时间线条目（按 seq 升序）。"""

    items: list[dict[str, Any]] = []
    for event in events:
        if payload_run_id(event) != run_id and not (
            event.type is EventType.ADVICE_DELIVERED and payload_run_ref(event) == run_id
        ):
            continue
        kind = event.type
        payload = event.payload or {}

        if kind is EventType.RUN_STARTED:
            items.append(
                _item(event, phase="intake", title="开始执行", detail=f"kind={payload.get('kind') or ''}", node=True)
            )
        elif kind is EventType.INTENT_ROUTED:
            items.append(
                _item(
                    event,
                    phase="intake",
                    title=f"意图：{payload.get('type') or '?'}",
                    detail=str(payload.get("reason") or ""),
                )
            )
        elif kind is EventType.PLAN_PROPOSED:
            items.append(_item(event, phase="plan", title="起草计划", detail=f"version={payload.get('version')}"))
        elif kind is EventType.PLAN_REJECTED:
            items.append(
                _item(event, phase="plan", title="计划被退回", detail=str(payload.get("summary") or ""), status="warn")
            )
        elif kind is EventType.PLAN_FROZEN:
            steps = (payload.get("plan") or {}).get("steps") or []
            names = ", ".join(f"{s.get('id')}:{s.get('tool')}" for s in steps)
            items.append(_item(event, phase="plan", title=f"计划冻结（{len(steps)} 步）", detail=names, node=True))
        elif kind is EventType.PLAN_AMENDED:
            items.append(
                _item(
                    event,
                    phase="plan",
                    title=f"计划修订 v{payload.get('version')}",
                    detail=str(payload.get("reason") or ""),
                    status="warn",
                )
            )
        elif kind is EventType.STEP_STARTED:
            step_id = str(payload.get("step_id") or "?")
            items.append(
                _item(
                    event,
                    phase="execute",
                    title=f"{step_id} 开始",
                    detail=f"attempt={payload.get('attempt')}",
                    status="live",
                    step_id=step_id,
                    node=True,
                )
            )
        elif kind is EventType.STEP_FINISHED:
            step_id = str(payload.get("step_id") or "?")
            ok = str(payload.get("status") or "") == "ok"
            raw_outputs, raw_truncated = _raw_outputs(payload.get("observations"))
            item = _item(
                event,
                phase="execute",
                title=f"{step_id} {'完成' if ok else '失败'}",
                detail=_step_line(payload),
                status="ok" if ok else "bad",
                step_id=step_id,
            )
            item["raw_outputs"] = raw_outputs
            item["raw_truncated"] = raw_truncated
            items.append(item)
        elif kind is EventType.STEP_VERIFIED:
            step_id = str(payload.get("step_id") or "?")
            passed = str(payload.get("result") or "") == "pass"
            verification = str(payload.get("verification") or VerificationKind.EXECUTION_ONLY.value)
            postcondition = str(payload.get("postcondition") or "")
            if verification == VerificationKind.CONTRACT:
                title = f"{step_id} 合同证据{'通过' if passed else '未通过'}"
                detail = postcondition or str(payload.get("reason") or "")
            else:
                title = f"{step_id} 仅执行成功" if passed else f"{step_id} 执行未通过"
                detail = str(payload.get("reason") or "")
            item = _item(
                event,
                phase="verify",
                title=title,
                detail=detail,
                status="ok" if passed else "bad",
                step_id=step_id,
                node=True,
            )
            item["verification"] = verification
            items.append(item)
        elif kind is EventType.FAILURE_CLASSIFIED:
            items.append(
                _item(
                    event,
                    phase="execute",
                    title=f"{payload.get('step_id') or '?'} 失败分类：{payload.get('class') or '?'}",
                    detail=str(payload.get("reason") or ""),
                    status="bad",
                )
            )
        elif kind is EventType.APPROVAL_REQUESTED:
            items.append(
                _item(
                    event,
                    phase="execute",
                    title=f"{payload.get('step_id') or '?'} 等待人工确认",
                    detail=str(payload.get("context") or ""),
                    status="warn",
                )
            )
        elif kind is EventType.APPROVAL_RESOLVED:
            applied = bool(payload.get("applied"))
            items.append(
                _item(
                    event,
                    phase="execute",
                    title="人工决定：" + ("批准" if applied else "未生效"),
                    detail=str(payload.get("reason") or ""),
                    status="ok" if applied else "warn",
                )
            )
        elif kind is EventType.STEP_INVALIDATED:
            items.append(
                _item(
                    event,
                    phase="verify",
                    title=f"{payload.get('step_id') or '?'} 被判定失效",
                    detail=str(payload.get("reason") or ""),
                    status="warn",
                )
            )
        elif kind is EventType.REPORT_RENDERED:
            result = payload.get("result") or {}
            items.append(
                _item(
                    event,
                    phase="deliver",
                    title="生成报告",
                    detail=str(result.get("summary") or ""),
                    node=True,
                )
            )
        elif kind is EventType.RUN_COMPLETED:
            items.append(
                _item(
                    event,
                    phase="deliver",
                    title="执行完成",
                    detail=str((payload.get("result") or {}).get("summary") or ""),
                    node=True,
                )
            )
        elif kind is EventType.RUN_FAILED:
            items.append(
                _item(
                    event,
                    phase="deliver",
                    title="失败",
                    detail=str(payload.get("reason") or ""),
                    status="bad",
                    node=True,
                )
            )
        elif kind is EventType.RUN_CANCELLED:
            items.append(
                _item(
                    event,
                    phase="deliver",
                    title="已取消",
                    detail=str(payload.get("reason") or ""),
                    status="skip",
                    node=True,
                )
            )
        elif kind is EventType.ADVICE_DELIVERED:
            delivery = payload.get("delivery") or {}
            items.append(
                _item(
                    event,
                    phase="deliver",
                    title=f"交付（{payload.get('mode') or '?'}）",
                    # 有模型解读就展示解读；没有时展示事实块，不能让交付节点空着。
                    detail=str(delivery.get("interpretation") or delivery.get("facts") or delivery.get("text") or ""),
                    node=True,
                )
            )

    # 历史 run 的"开始"节点不能永远闪：用该步的最终状态覆盖 live。
    final = step_statuses(events, run_id)
    for item in items:
        if item["step_id"] and item["status"] == "live" and item["step_id"] in final:
            item["status"] = final[item["step_id"]]
    return items


def timeline_nodes(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """星图节点：时间线里标了 ``node`` 的条目，按顺序编号。"""

    return [dict(item, index=index) for index, item in enumerate(i for i in items if i["node"])]


def step_statuses(events: Iterable[Event], run_id: str) -> dict[str, str]:
    """每步的**最终**状态（不是转移次数）：给星图着色用。"""

    states: dict[str, str] = {}
    for event in events:
        if payload_run_id(event) != run_id or event.type is not EventType.STEP_STATE_CHANGED:
            continue
        payload = event.payload or {}
        if not is_legal_transition(payload):
            continue
        step_id = str(payload.get("step_id") or "")
        to = str(payload.get("to") or "")
        if step_id and to:
            states[step_id] = _STATUS_TONE.get(to, "pending")
    return states


def verification_summary(events: Iterable[Event], run_id: str) -> dict[str, int]:
    """D-062：run 级验证等级计数（contract / execution_only / not_applicable）。

    只数最后一次 `step.verified`（同一步重试/修复后以最新一次为准）；从未判定的
    步骤记 not_applicable。这是展示事实，不是语义结论。
    """
    per_step: dict[str, str] = {}
    for event in events:
        if payload_run_id(event) != run_id or event.type is not EventType.STEP_VERIFIED:
            continue
        step_id = str((event.payload or {}).get("step_id") or "")
        if step_id:
            per_step[step_id] = str((event.payload or {}).get("verification") or VerificationKind.EXECUTION_ONLY.value)

    counts = {
        VerificationKind.CONTRACT.value: 0,
        VerificationKind.EXECUTION_ONLY.value: 0,
        VerificationKind.NOT_APPLICABLE.value: 0,
    }
    for label in per_step.values():
        if label in counts:
            counts[label] += 1
    plan_steps = 0
    for event in events:
        if payload_run_id(event) != run_id or event.type not in (EventType.PLAN_FROZEN, EventType.PLAN_AMENDED):
            continue
        plan_steps = len(((event.payload or {}).get("plan") or {}).get("steps") or [])
    counts[VerificationKind.NOT_APPLICABLE.value] += max(0, plan_steps - len(per_step))
    return counts


def run_verdict_label(events: Iterable[Event], run_id: str) -> str:
    """run 的终态人话；没有终态返回空串。"""

    label = ""
    for event in events:
        if payload_run_id(event) != run_id:
            continue
        if event.type is EventType.RUN_COMPLETED:
            label = RunStatus.COMPLETED.value
        elif event.type is EventType.RUN_FAILED:
            label = RunStatus.FAILED.value
        elif event.type is EventType.RUN_CANCELLED:
            label = RunStatus.CANCELLED.value
    return label
