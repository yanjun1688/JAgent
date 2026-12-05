"""JAgent v8 · 运行验证视图（D-032：LLM 的结论必须可对账）。

用户需求：会话里模型说"完成了"不算数——事后要能翻出那次任务的事件链，
自己核对「声称 vs 证据」。本模块从事件流构建核对视图：每一步的工具/参数/
观测/断言/最终状态/失效记录，加上全部模型调用与一致性结论。

**纯派生，零新存储**：链路数据本来就在 events.db（append-only），这里只做
投影——与 metrics.py 同款的中立模块口径。
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from .contracts import (
    Event,
    EventType,
    RunStatus,
    StepStatus,
    VerificationKind,
    is_legal_transition,
    payload_run_id,
    payload_run_ref,
    plan_from_dict,
)
from .harness.ownership import owner_session_id

_REQUIRED_STATUSES = (StepStatus.PASSED, StepStatus.SKIPPED)

#: 模型调用的作用域（D-052 / D-031⑤）：token 归会话级，不归单 run。
#: 本视图在 ``model_calls``（run 归属，生产路径恒空）之外另列同会话调用。
MODEL_CALLS_SCOPE = "session"

#: 诚实作用域声明（D-062）：一致性 ≠ 真相。本视图只核对证据链，不声称动作符合
#: 用户请求；`execution_only` 只表示工具执行成功，不代表结果语义正确。
DISCLAIMER = (
    "本视图只核对「声称 vs 证据链」的一致性；contract 表示工具合同后置条件为真，"
    "execution_only 只表示工具执行成功。两者都不代表动作符合你的请求；"
    "语义真相需由人对照原始请求与工具原始返回裁决。"
)


def run_verification(events: Iterable[Event], run_id: str) -> dict[str, Any]:  # noqa: C901 - 预存复杂度热点（架构审计 §3 P1-1 God Object），待专项重构；门禁仍拦截新增热点
    """把一次 run 的「声称」与「证据」并列成可核对视图。

    - ``claimed``：run 级事件的结论（completed / failed / cancelled + 原因）；
    - ``steps``：每步的工具、参数、观测、断言逐条结果、最终状态、尝试次数、
      是否被失效过——「完成了」的每一条证据都在这里；
    - ``model_calls``：run 归属的模型调用（RVW-36 口径，生产路径恒空——model.called
      不带 run_id）；
    - ``session_model_calls``：同会话全部模型调用（与 run 无关，D-031⑤ token 归会话级）；
      作用域由 ``model_calls_scope`` 声明；
    - ``delivery``：本轮 run 的最终交付（mode / text / artifact_id）；没有交付时为 None；
    - ``consistent`` / ``problems``：声称与证据的对账结论——completed 必须所有
      必需步骤 passed 且断言通过；failed 必须有可追溯的失败原因。
    """
    events = list(events)
    in_run = [
        e
        for e in events
        if payload_run_id(e) == run_id or (e.type is EventType.ADVICE_DELIVERED and payload_run_ref(e) == run_id)
    ]
    if not in_run:
        return {}

    # D-052：run 的归属会话只从事件事实推导（首条 RUN_STARTED.session_id）。
    # 缺 RUN_STARTED 的 hand-seeded 视图返回 None，此时 session_model_calls 为空。
    session_id = owner_session_id(in_run, run_id)

    claimed_verdict = "none"
    fail_reason = ""
    for event in in_run:
        if event.type is EventType.RUN_COMPLETED:
            claimed_verdict = RunStatus.COMPLETED
        elif event.type is EventType.RUN_FAILED:
            claimed_verdict = RunStatus.FAILED
            fail_reason = str(event.payload.get("reason") or "")
        elif event.type is EventType.RUN_CANCELLED:
            claimed_verdict = RunStatus.CANCELLED

    plan = None
    for event in in_run:
        # 证据视图跟随**最新**计划：plan.amended（D-019 载全量计划）覆盖冻结版，
        # 否则修复改了参数后，审计显示的是"没跑过的旧参数"（D-032 review 修复）。
        if event.type in (EventType.PLAN_FROZEN, EventType.PLAN_AMENDED):
            plan = plan_from_dict(event.payload["plan"])

    attempts: dict[str, int] = {}
    observations: dict[str, dict[str, Any]] = {}
    error_codes: dict[str, str | None] = {}
    checks: dict[str, list[dict[str, Any]]] = {}
    verified_result: dict[str, str] = {}
    verified_reason: dict[str, str] = {}
    verification_kind: dict[str, str] = {}
    postcondition: dict[str, str] = {}
    classes: dict[str, dict[str, Any]] = {}
    invalidated: list[dict[str, Any]] = []
    model_calls: list[dict[str, Any]] = []
    session_model_calls: list[dict[str, Any]] = []
    deliveries: list[dict[str, Any]] = []
    for event in events:
        kind = event.type
        payload = event.payload
        if kind is EventType.STEP_STARTED and payload_run_id(event) == run_id:
            step_id = str(payload.get("step_id") or "")
            attempts[step_id] = attempts.get(step_id, 0) + 1
        elif kind is EventType.STEP_FINISHED and payload_run_id(event) == run_id:
            step_id = str(payload.get("step_id") or "")
            observations[step_id] = dict(payload.get("observations") or {})
            error_codes[step_id] = payload.get("error_code")
        elif kind is EventType.STEP_VERIFIED and payload_run_id(event) == run_id:
            step_id = str(payload.get("step_id") or "")
            checks[step_id] = list(payload.get("checks") or [])
            verified_result[step_id] = str(payload.get("result") or "")
            verified_reason[step_id] = str(payload.get("reason") or "")
            verification_kind[step_id] = str(payload.get("verification") or "")
            postcondition[step_id] = str(payload.get("postcondition") or "")
        elif kind is EventType.FAILURE_CLASSIFIED and payload_run_id(event) == run_id:
            step_id = str(payload.get("step_id") or "")
            classes[step_id] = {
                "class": payload.get("class"),
                "error_code": payload.get("error_code"),
                "reason": payload.get("reason"),
            }
        elif kind is EventType.STEP_INVALIDATED and payload_run_id(event) == run_id:
            invalidated.append({"step_id": payload.get("step_id"), "reason": payload.get("reason")})
        elif kind is EventType.MODEL_CALLED and payload_run_id(event) == run_id:
            model_calls.append(dict(payload))
        elif kind is EventType.ADVICE_DELIVERED and payload_run_ref(event) == run_id:
            raw_delivery = payload.get("delivery")
            raw_advice = payload.get("advice")
            delivery: dict[str, Any] = raw_delivery if isinstance(raw_delivery, dict) else {}
            advice: dict[str, Any] = raw_advice if isinstance(raw_advice, dict) else {}
            deliveries.append(
                {
                    "mode": payload.get("mode"),
                    "text": str(delivery.get("text") or advice.get("body") or ""),
                    "artifact_id": payload.get("artifact_id"),
                }
            )
        # 独立的 if（不是 elif）：同一调用可同时进 run 归属与会话归属两个视图。
        # 生产路径 model.called 不带 run_id，故只进这里——router/planner/reporter 可见。
        if kind is EventType.MODEL_CALLED and session_id is not None and event.session_id == session_id:
            session_model_calls.append(dict(payload))

    plan_steps = {
        step.id: {"tool": step.tool, "args": dict(step.args or {}), "required": step.required}
        for step in (plan.steps if plan is not None else ())
    }

    steps: list[dict[str, Any]] = []
    problems: list[str] = []
    for step_id, meta in plan_steps.items():
        status: str = StepStatus.PENDING
        for event in in_run:
            if (
                event.type is EventType.STEP_STATE_CHANGED
                and event.payload.get("step_id") == step_id
                and is_legal_transition(event.payload)
            ):
                status = str(event.payload.get("to") or status)
        verification_label = verification_kind.get(step_id, VerificationKind.NOT_APPLICABLE.value)
        entry = {
            "step_id": step_id,
            "tool": meta["tool"],
            "args": meta["args"],
            "status": status,
            "attempts": attempts.get(step_id, 0),
            "verified": verified_result.get(step_id, ""),
            "verification": verification_label,
            "postcondition": postcondition.get(step_id, ""),
            "checks": checks.get(step_id, []),
            "observations": observations.get(step_id, {}),
            "error_code": error_codes.get(step_id),
            "failure": classes.get(step_id),
            "invalidated": any(i.get("step_id") == step_id for i in invalidated),
        }
        steps.append(entry)
        if claimed_verdict == RunStatus.COMPLETED:
            # 非必需步骤被合法跳过不构成矛盾；必需步骤 skipped 必须报问题（RVW-35）。
            skipped_required = status == StepStatus.SKIPPED and meta.get("required", True)
            if status not in _REQUIRED_STATUSES or skipped_required:
                problems.append(f"声称 completed 但步骤 {step_id} 终态是 {status!r}")
            # 执行过的步骤必须有验证事实（execution_only 也算）；没有就是证据链缺口。
            if status == StepStatus.PASSED and entry["verified"] != "pass":
                problems.append(f"声称 completed 但步骤 {step_id} 验证结果缺失或未通过")

    # 步骤顺序 = 计划顺序（DAG 的读法），不按字符串排序：step_10 不能排到
    # step_2 前面——那会让"逐步核对"看到的顺序和实际执行顺序不一致。

    if claimed_verdict == RunStatus.FAILED and not fail_reason:
        problems.append("声称 failed 但没有可追溯的失败原因")
    if claimed_verdict == "none":
        problems.append("没有终态事件：run 未到 completed/failed/cancelled")

    verification_counts = {
        VerificationKind.CONTRACT.value: sum(1 for item in steps if item["verification"] == VerificationKind.CONTRACT),
        VerificationKind.EXECUTION_ONLY.value: sum(
            1 for item in steps if item["verification"] == VerificationKind.EXECUTION_ONLY
        ),
        VerificationKind.NOT_APPLICABLE.value: sum(
            1 for item in steps if item["verification"] == VerificationKind.NOT_APPLICABLE
        ),
    }
    return {
        "run_id": run_id,
        "claimed": {"verdict": claimed_verdict, "fail_reason": fail_reason},
        "verification": verification_counts,
        "execution_only_steps": [
            item["step_id"] for item in steps if item["verification"] == VerificationKind.EXECUTION_ONLY
        ],
        "steps": steps,
        "model_calls": model_calls,
        "session_model_calls": session_model_calls,
        "model_calls_scope": MODEL_CALLS_SCOPE,
        "delivery": deliveries[-1] if deliveries else None,
        "invalidations": invalidated,
        "consistent": not problems,
        "problems": problems,
        "disclaimer": DISCLAIMER,
    }
