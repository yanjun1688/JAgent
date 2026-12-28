"""HTTP 兼容层：把 PES 的请求视图映射成前端已依赖的字段形状。

**为什么有这一层**：`ui-admin/` 的 26 个调用是按旧契约写的。与其改前端，不如在
HTTP 边界做一次形状映射——内核仍是 PES 三段式，这一层只做"投影 + 改名"，
不做判定、不写事件、不调模型。

代价（必须写清）：HTTP 边界上保留了旧字段名（`/chat`、`/api/runs`、`console`
里的 `loop/flow` 等）。它们只是视图，不代表 PES 内核回到旧语义。
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from .contracts import Event, EventType
from .projection import RequestView, project

#: 事件 → 运行台的"边"（src/dst/verb/phase/tone）。前端只用于画流向。
_FLOW: dict[str, tuple[str, str, str, str, str]] = {
    EventType.RUN_STARTED.value: ("user", "session", "受理", "intake", "ok"),
    EventType.CONTEXT_CREATED.value: ("user", "session", "建请求", "intake", "ok"),
    EventType.STAGE_STARTED.value: ("session", "runner", "进入阶段", "plan", "live"),
    EventType.STAGE_FINISHED.value: ("runner", "session", "阶段收口", "plan", "ok"),
    EventType.MODEL_CALLED.value: ("session", "model", "调用模型", "plan", "live"),
    EventType.PLAN_PROPOSED.value: ("planner", "session", "起草计划", "plan", "live"),
    EventType.PLAN_REJECTED.value: ("planner", "session", "计划退回", "plan", "warn"),
    EventType.PLAN_DEGRADED.value: ("planner", "session", "规则兜底", "plan", "warn"),
    EventType.PLAN_FROZEN.value: ("planner", "executor", "冻结派发", "plan", "ok"),
    EventType.PLAN_REVISED.value: ("planner", "executor", "有界修订", "plan", "warn"),
    EventType.STEP_STARTED.value: ("executor", "registry", "调用工具", "execute", "live"),
    EventType.STEP_FINISHED.value: ("registry", "executor", "返回观测", "execute", "ok"),
    EventType.ARTIFACT_WRITTEN.value: ("executor", "artifacts", "落产物", "execute", "ok"),
    EventType.STEP_VERIFIED.value: ("verifier", "statemachine", "判定", "verify", "ok"),
    EventType.FAILURE_CLASSIFIED.value: ("verifier", "classifier", "失败分类", "execute", "bad"),
    EventType.COMMITMENT_DECIDED.value: ("classifier", "repair", "承诺裁决", "execute", "warn"),
    EventType.APPROVAL_REQUESTED.value: ("executor", "human", "请求确认", "execute", "warn"),
    EventType.APPROVAL_RECEIVED.value: ("human", "session", "人工决定", "execute", "ok"),
    EventType.RUN_SUSPENDED.value: ("runner", "statemachine", "挂起", "execute", "warn"),
    EventType.RUN_RESUMED.value: ("human", "runner", "恢复", "execute", "live"),
    EventType.SUMMARY_RENDERED.value: ("reporter", "session", "收口结论", "deliver", "ok"),
    EventType.WRITEBACK_COMMITTED.value: ("reporter", "eventlog", "写回系统", "deliver", "ok"),
    EventType.RUN_COMPLETED.value: ("runner", "user", "完成", "deliver", "ok"),
    EventType.RUN_FAILED.value: ("runner", "user", "失败", "deliver", "bad"),
    EventType.RUN_CANCELLED.value: ("user", "runner", "取消", "deliver", "warn"),
}

_PHASES = (
    ("planning", "计划"),
    ("executing", "执行"),
    ("summarizing", "收口"),
)

#: PES 请求状态 → 前端 `ChatStatus`。
_CHAT_STATUS = {
    "completed": "answered",
    "failed": "failed",
    "cancelled": "cancelled",
    "waiting_human": "waiting_human",
    "needs_input": "needs_input",
}


def _step_views(view: RequestView) -> list[dict[str, Any]]:
    out = []
    for step_id in view.step_order:
        step = view.steps[step_id]
        out.append(
            {
                "id": step_id,
                "status": "passed" if step.status == "passed" else (step.status or "pending"),
                "verification": step.verification or "not_applicable",
                "postcondition": step.error_code or "",
                "duration_ms": step.duration_ms,
                "tool": step.tool,
            }
        )
    return out


def _verification_counts(view: RequestView) -> dict[str, int]:
    contract = execution_only = not_applicable = 0
    for step in view.steps.values():
        if step.status != "passed":
            not_applicable += 1
        elif step.verification == "contract":
            contract += 1
        elif step.verification == "execution_only":
            execution_only += 1
        else:
            not_applicable += 1
    return {
        "contract": contract,
        "execution_only": execution_only,
        "not_applicable": not_applicable,
        "verified_steps": contract,
        "execution_only_steps": execution_only,
    }


def _approval(view: RequestView) -> dict[str, Any] | None:
    for approval in view.approvals:
        if approval.get("decision"):
            continue
        return {
            "step_id": str(approval.get("step_id") or ""),
            "what": f"{approval.get('tool') or ''} {approval.get('step_id') or ''}".strip(),
            "expires_at": float(approval.get("expires_at") or 0),
        }
    return None


def humanize_error(reason: str) -> str:
    """将底层机器错误码映射为用户可读的中文说明，同时保留关键定位线索。"""
    raw = (reason or "").strip()
    if not raw:
        return ""
    lower = raw.lower()
    mapping: tuple[tuple[str, str], ...] = (
        ("approval_timeout", "审批等待超过 30 秒未确认，任务已自动取消。"),
        ("sandbox_denied", "操作被安全沙箱策略拦截（路径越界或命令不在允许范围内）。"),
        ("invalid_args", "工具参数格式或跨步字段绑定有误，导致步骤未能执行。"),
        ("not_found", "目标文件、接口或资源不存在。"),
        ("tool_exception", "外部工具或沙箱执行过程中发生异常。"),
        ("plan_unavailable", "模型未能生成可执行的有效计划，请补充更明确的指令或上下文后重试。"),
        ("budget_exhausted:max_wall_s", "任务执行超时（已达到最大运行时间限制）。"),
        ("budget_exhausted:max_tokens", "单次子任务上下文 Token 消耗达到上限，建议拆小目标后重试。"),
        ("max_epochs_exhausted", "多轮任务已达到最大推进轮数上限。"),
        ("replan_unavailable", "多次自动纠偏后仍未能完成剩余步骤。"),
        ("cancelled", "已取消本次执行。"),
    )
    for key, msg in mapping:
        if key in lower:
            return f"{msg}（原因：{raw}）"
    return raw


def run_view(events: list[Event]) -> dict[str, Any]:
    """`GET /runs/{id}` → RunView。"""
    view = project(events)
    summary = (view.summary or {}).get("conclusion") or humanize_error(view.failure_reason)
    if view.status == "cancelled" and not summary:
        summary = "已取消本次执行。"
    question = None
    if view.clarify:
        question = {
            "text": str(view.clarify.get("question") or ""),
            "options": list(view.clarify.get("options") or []),
            "slot": "input",
        }
    payload: dict[str, Any] = {
        "status": view.status,
        "summary": summary,
        "steps": _step_views(view),
        "verification": _verification_counts(view),
        "needs_human": view.status == "waiting_human",
        "question": question,
        "approval": _approval(view),
    }
    if view.failure_reason:
        payload["error_code"] = view.failure_reason
    return payload


def chat_reply(events: list[Event], *, session_id: str) -> dict[str, Any]:
    """`POST /chat` 与 `POST /runs/{id}/decision` → ChatReply。"""
    view = project(events)
    summary = (view.summary or {}).get("conclusion") or humanize_error(view.failure_reason)
    answer: dict[str, Any] = {
        "status": _CHAT_STATUS.get(view.status, "answered"),
        "message": summary,
        "session_id": session_id,
        "run_id": view.request_id,
    }
    if view.failure_reason:
        answer["error_code"] = view.failure_reason
    if view.status == "needs_input" and view.clarify:
        answer["slot"] = "input"
        answer["choices"] = [{"label": str(o), "value": str(o)} for o in (view.clarify.get("options") or [])]
        answer["message"] = str(view.clarify.get("question") or summary)
    approval = _approval(view)
    if approval:
        answer["approval"] = approval
    delivery: dict[str, Any] = {
        "facts": _facts_text(view),
        "interpretation": summary,
        "fallback": {"bool": (view.summary or {}).get("generated_by") == "template", "reason": ""},
    }
    documents = _documents(view)
    if documents:
        delivery["documents"] = documents
    answer["delivery"] = delivery
    answer["result"] = {
        "verdict": "completed" if view.status == "completed" else view.status,
        "summary": summary,
        "steps": _step_views(view),
        "verification": _verification_counts(view),
    }
    return answer


def _facts_text(view: RequestView) -> str:
    lines = []
    for step_id in view.step_order:
        step = view.steps[step_id]
        mark = "✓" if step.status == "passed" else ("✗" if step.status == "failed" else "·")
        line = f"{mark} {step_id} {step.tool} [{step.status}]"
        if step.verification:
            line += f" {step.verification}"
        if step.error_code:
            line += f" — {step.error_code}"
        lines.append(line)
    return "\n".join(lines)


def _documents(view: RequestView) -> list[dict[str, Any]]:
    raw = (view.summary or {}).get("documents")
    if not isinstance(raw, list):
        return []
    documents: list[dict[str, Any]] = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        path, content = item.get("path"), item.get("content")
        if not isinstance(path, str) or not isinstance(content, str):
            continue
        documents.append(
            {
                "path": path,
                "content": content,
                "mime": str(item.get("mime") or "text/plain; charset=utf-8"),
                "language": str(item.get("language") or "text"),
                "bytes": item.get("bytes") if isinstance(item.get("bytes"), int) else len(content.encode("utf-8")),
                "truncated": bool(item.get("truncated")),
            }
        )
    return documents


def runs_page(all_events: dict[str, list[Event]], limit: int = 50) -> dict[str, Any]:
    """`GET /api/runs` → RunsPage（按最后事件时间倒序）。"""
    rows = []
    for request_id, events in all_events.items():
        if not events:
            continue
        view = project(events)
        rows.append(
            {
                "run_id": request_id,
                "status": view.status,
                "summary": (view.summary or {}).get("conclusion") or view.failure_reason or "",
                "updated_seq": events[-1].seq,
                "at": events[-1].at,
            }
        )
    rows.sort(key=lambda row: float(row["updated_seq"]), reverse=True)
    return {"runs": [] if limit <= 0 else rows[:limit]}


def sessions_page(
    all_events: dict[str, list[Event]], *, job_parents: Mapping[str, str] | None = None
) -> dict[str, Any]:
    """`GET /api/sessions` → SessionsPage（按会话把请求聚合）。"""
    parents = job_parents or {}
    grouped: dict[str, list[list[Event]]] = {}
    for events in all_events.values():
        if not events:
            continue
        raw_sid = events[0].session_id
        session_id = parents.get(raw_sid, raw_sid)
        grouped.setdefault(session_id, []).append(events)
    sessions: list[dict[str, Any]] = []
    for session_id, requests in grouped.items():
        requests.sort(key=lambda evs: evs[0].seq)
        first = requests[0]
        last = requests[-1]
        views = [project(evs) for evs in requests]
        title = _goal(first)[:120]
        sessions.append(
            {
                "session_id": session_id,
                "turns": len(requests),
                "runs": len(requests),
                "first_at": first[0].at,
                "last_at": last[-1].at,
                "title": title or session_id,
                "last_run_id": views[-1].request_id,
            }
        )
    sessions.sort(key=lambda row: float(row["last_at"]), reverse=True)
    return {"sessions": sessions}


def _goal(events: list[Event]) -> str:
    for event in events:
        if event.type is EventType.CONTEXT_CREATED:
            return str(event.payload.get("text") or "")
    return ""


def messages_page(
    all_events: dict[str, list[Event]],
    session_id: str,
    limit: int = 200,
    *,
    job_parents: Mapping[str, str] | None = None,
) -> dict[str, Any]:
    """`GET /api/sessions/{id}/messages` → 对话流（user / agent 交替）。"""
    parents = job_parents or {}
    messages: list[dict[str, Any]] = []
    requests = [
        evs for evs in all_events.values() if evs and parents.get(evs[0].session_id, evs[0].session_id) == session_id
    ]
    requests.sort(key=lambda evs: evs[0].seq)
    for events in requests:
        goal = _goal(events)
        if goal and (events[0].session_id == session_id or not messages):
            messages.append({"role": "user", "text": goal, "facts": "", "at": events[0].at, "seq": events[0].seq})
        view = project(events)
        text = (view.summary or {}).get("conclusion") or view.failure_reason or ""
        if view.status == "needs_input" and view.clarify:
            text = str(view.clarify.get("question") or "")
        if text:
            message: dict[str, Any] = {
                "role": "agent",
                "text": text,
                "facts": _facts_text(view),
                "at": events[-1].at,
                "seq": events[-1].seq,
            }
            documents = _documents(view)
            if documents:
                message["documents"] = documents
            messages.append(message)
    return {"messages": [] if limit <= 0 else messages[-limit:]}


def console_view(events: list[Event]) -> dict[str, Any]:
    """`GET /api/runs/{id}/console` → ConsoleView（运行台快照）。"""
    view = project(events)
    counts = {phase: 0 for phase, _ in _PHASES}
    for event in events:
        stage = str(event.payload.get("stage") or "")
        if stage in counts:
            counts[stage] += 1
    active_stage = ""
    for phase, _ in _PHASES:
        state = view.stages.get(phase) or {}
        if state.get("started_at") and "duration_ms" not in state:
            active_stage = phase
    phases = [
        {"id": phase, "label": label, "count": counts[phase], "active": active_stage == phase}
        for phase, label in _PHASES
    ]

    rows: list[dict[str, Any]] = []
    activity: dict[str, dict[str, Any]] = {}
    prev_at = events[0].at if events else 0.0
    for event in events:
        src, dst, verb, phase, tone = _FLOW.get(
            event.type.value, ("session", "session", event.type.value, "plan", "ok")
        )
        delta = (event.at - prev_at) * 1000
        prev_at = event.at
        rows.append(
            {
                "seq": event.seq,
                "at": event.at,
                "type": event.type.value,
                "phase": phase,
                "src": src,
                "dst": dst,
                "verb": verb,
                "tone": tone,
                "brief": (
                    f"{event.type.value} {event.payload.get('step_id') or event.payload.get('stage') or ''}"
                ).strip(),
                "bytes": 0,
                "delta_ms": int(delta) if delta > 0 else None,
                "key": tone in {"ok", "bad", "warn", "live"},
            }
        )
        activity[dst] = {"seq": event.seq, "at": event.at, "tone": tone, "phase": phase}

    steps = [
        {
            "id": step_id,
            "tool": view.steps[step_id].tool,
            "arg": "",
            "gated": False,
            "required": True,
            "status": view.steps[step_id].status,
            "verification": view.steps[step_id].verification or "not_applicable",
            "attempts": view.steps[step_id].attempts,
            "duration_ms": view.steps[step_id].duration_ms,
            "dispatched": True,
            "finished": view.steps[step_id].status in {"passed", "failed"},
            "verified": bool(view.steps[step_id].verification),
            "approval": "",
            "error_code": view.steps[step_id].error_code or "",
        }
        for step_id in view.step_order
    ]
    started_at = events[0].at if events else 0.0
    last_at = events[-1].at if events else 0.0
    return {
        "run_id": view.request_id,
        "session_id": view.session_id or None,
        "goal": _goal(events),
        "started_at": started_at,
        "last_at": last_at,
        "approval_labels": {},
        "loop": {
            "phases": phases,
            "events": len(events),
            "round": view.plan_version,
            "settled": len(view.passed_steps()),
            "total": len(view.steps),
            "debt": len(view.plan_rejections),
            "duration_s": round(last_at - started_at, 3) if events else 0.0,
            "status": view.status,
        },
        "steps": steps,
        "flow": {"rows": rows, "folded": len(rows)},
        "activity": activity,
        "terminal": {
            "status": view.status,
            "summary": (view.summary or {}).get("conclusion") or view.failure_reason or "",
            "verdict": "completed" if view.status == "completed" else view.status,
        },
        "unmapped_components": [],
        # 控制面：PES 与"只会执行的脚本"真正的差别在这里——阶段耗时、模型分布、
        # 计划修订、承诺裁决、写回。前端只读展示，不参与任何判定。
        "control": {
            "stages": {
                name: {"duration_ms": state.get("duration_ms"), "version": state.get("version")}
                for name, state in view.stages.items()
            },
            "models_by_stage": view.models_by_stage(),
            "revisions": view.revised,
            "decisions": view.decisions,
            "writebacks": view.writebacks,
            "plan_attempts": view.plan_attempts,
            "plan_rejections": view.plan_rejections,
            "degraded": view.degraded,
        },
        #: S5 成本展示：预算消耗与真实 token 用量（来自 model.called / budget.consumed）。
        "cost": {
            "budget": dict(view.budget),
            "tokens_in": sum(int(call.get("tokens_in") or 0) for call in view.model_calls),
            "tokens_out": sum(int(call.get("tokens_out") or 0) for call in view.model_calls),
            "calls": len(view.model_calls),
        },
        "empty": not events,
        "degraded": view.degraded,
        "plan_rejections": view.plan_rejections,
        "illegal": view.illegal,
    }


def verify_view(events: list[Event]) -> dict[str, Any]:
    """`GET /api/runs/{id}/verify` → VerifyView（声称 vs 证据）。"""
    view = project(events)
    problems: list[str] = []
    for step_id in view.step_order:
        step = view.steps[step_id]
        if step.status == "failed":
            problems.append(f"{step_id} 失败：{step.error_code or '未给出错误码'}")
    for illegal in view.illegal:
        problems.append(f"非法状态转移：{illegal.get('from')} → {illegal.get('to')}")
    steps = []
    for step_id in view.step_order:
        step = view.steps[step_id]
        steps.append(
            {
                "step_id": step_id,
                "tool": step.tool,
                "args": {},
                "status": step.status,
                "verification": step.verification or "not_applicable",
                "checks": [],
                "observations": step.observations,
            }
        )
    counts = _verification_counts(view)
    return {
        "run_id": view.request_id,
        "claimed": {
            "verdict": "completed" if view.status == "completed" else view.status,
            "fail_reason": view.failure_reason,
        },
        "verification": counts,
        "execution_only_steps": counts["execution_only"],
        "steps": steps,
        "model_calls": view.model_calls,
        "consistent": view.status == "completed",
        "problems": problems,
    }


def export_view(events: list[Event]) -> dict[str, Any]:
    """`GET /api/runs/{id}/export` → 一页结论 + 证据包（markdown）。"""
    view = project(events)
    summary = (view.summary or {}).get("conclusion") or view.failure_reason or "（无结论）"
    reasons = (view.summary or {}).get("reasons") or []
    lines = [
        f"# 运行 {view.request_id}",
        "",
        f"- 状态：{view.status}",
        f"- 计划版本：{view.plan_version}（digest `{view.plan_digest[:16]}`）",
        f"- 模型调用：{view.models_by_stage()}",
        "",
        "## 结论",
        summary,
        "",
        "## 理由",
    ]
    for reason in reasons:
        lines.append(f"- [{reason.get('kind')}] {reason.get('text')}（{reason.get('ref') or '-'}）")
    lines.extend(["", "## 事实"])
    lines.append(_facts_text(view))
    lines.extend(["", "## 事件"])
    for event in events:
        lines.append(f"- {event.seq} `{event.type.value}`")
    one_pager = "\n".join(lines)
    return {
        "run_id": view.request_id,
        "one_pager": one_pager,
        "evidence_package": one_pager,
    }
