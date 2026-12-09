"""运行台投影：事件 → 部件路由 / 相位 / 行。

前端不解析事件是既有纪律（见 `timeline.py`）。运行台要回答"事件流过哪个
部件"，这件事只能由后端做：35 个事件类型如果散在前端 TS 里，事件词表一变
就是第六处静默漂移。`ROUTES` 覆盖全部 `EventType`，`tests/v8/test_flow.py`
用一条"缺一即红"的断言兜住。

纯派生：不写事件、不调模型、不改状态。
"""

from __future__ import annotations

import json
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any

from .contracts import Event, EventType, payload_run_id

#: 与 `timeline.PHASES` 一致；环按这个顺序画。
PHASES: tuple[str, ...] = ("intake", "plan", "execute", "verify", "deliver")

PHASE_LABEL: dict[str, str] = {
    "intake": "受理",
    "plan": "计划",
    "execute": "执行",
    "verify": "验收",
    "deliver": "交付",
}


@dataclass(frozen=True)
class Group:
    id: str
    label: str


@dataclass(frozen=True)
class Component:
    """一个部件（架构图上的框 + 少量实现层节点）。

    ``short`` 是流表"路由"列用的短名（两三个字，横向放得下）。
    ``layer``：core = 架构图上的组件；impl = 实现层（Writer/Runner）；
    external = 用户与模型。前端按 layer 决定画法，不改语义。
    """

    id: str
    label: str
    short: str
    group: str
    layer: str = "core"


GROUPS: tuple[Group, ...] = (
    Group("entry", "入口"),
    Group("loop", "执行环"),
    Group("base", "底座"),
    Group("external", "外部"),
)

COMPONENTS: tuple[Component, ...] = (
    Component("session", "Session 会话", "Session", "entry"),
    Component("router", "Router 意图", "Router", "entry"),
    Component("clarify", "Clarify 追问", "Clarify", "entry"),
    Component("propose", "Propose 建议", "Propose", "entry"),
    Component("planner", "Planner 计划", "Planner", "loop"),
    Component("executor", "Executor 执行", "Executor", "loop"),
    Component("verifier", "Verifier 验证", "Verifier", "loop"),
    Component("classifier", "失败分类", "失败分类", "loop"),
    Component("repair", "Repair 重规划", "Repair", "loop"),
    Component("reporter", "Reporter 报告", "Reporter", "loop"),
    Component("human", "人工确认", "人工确认", "base"),
    Component("eventlog", "Event Log 事件库", "事件库", "base"),
    Component("artifacts", "Artifact 产物库", "产物库", "base"),
    Component("statemachine", "状态机", "状态机", "base"),
    Component("registry", "Tool Registry 工具表", "工具表", "base"),
    Component("writer", "Writer 写入门禁", "Writer", "base", "impl"),
    Component("runner", "Runner 执行环", "Runner", "base", "impl"),
    Component("user", "用户", "用户", "external", "external"),
    Component("model", "LLM 模型", "LLM", "external", "external"),
)

#: 右侧"不变量"区：宪法里三句最硬的约束（展示事实，不是新规则）。
INVARIANTS: tuple[str, ...] = (
    "执行阶段无 LLM",
    "pass/fail 只由 Verifier 出",
    "派发前 Plan 必须冻结",
)


@dataclass(frozen=True)
class Route:
    """一条架构边：事件发生时，事实从哪个部件走到哪个部件。"""

    src: str
    dst: str
    verb: str
    phase: str
    tone: str = "ok"
    #: 关键事件：默认流表显示；False 的只在"全部事件"里出现。
    key: bool = True


#: 事件类型 → 架构边。覆盖 `EventType` 全量（测试钉住）。
ROUTES: dict[EventType, Route] = {
    EventType.TURN_RECEIVED: Route("user", "session", "受理目标", "intake"),
    EventType.INTENT_ROUTED: Route("session", "router", "路由", "intake"),
    EventType.INTENT_CONFIRMED: Route("router", "session", "确认意图", "intake"),
    EventType.CLARIFY_ASKED: Route("clarify", "user", "追问", "intake", "warn"),
    EventType.SLOT_UPDATED: Route("user", "session", "补槽位", "intake"),
    EventType.TURN_ENDED: Route("session", "user", "收口", "deliver"),
    EventType.PLAN_PROPOSED: Route("planner", "session", "起草计划", "plan", "live"),
    EventType.PLAN_REJECTED: Route("planner", "session", "计划退回", "plan", "warn"),
    EventType.PLAN_FROZEN: Route("planner", "executor", "冻结派发", "plan"),
    EventType.PLAN_AMENDED: Route("repair", "planner", "重规划", "plan", "warn"),
    EventType.STEP_STATE_CHANGED: Route("statemachine", "statemachine", "状态转移", "execute", key=False),
    EventType.STEP_STARTED: Route("executor", "registry", "调用工具", "execute", "live"),
    EventType.STEP_FINISHED: Route("registry", "executor", "返回观测", "execute"),
    EventType.ARTIFACT_WRITTEN: Route("executor", "artifacts", "落产物", "execute"),
    EventType.STEP_VERIFIED: Route("verifier", "statemachine", "判定", "verify"),
    EventType.STEP_FINGERPRINTED: Route("runner", "eventlog", "记指纹", "execute", key=False),
    EventType.FAILURE_CLASSIFIED: Route("verifier", "classifier", "失败分类", "execute", "bad"),
    EventType.BUDGET_CONSUMED: Route("executor", "session", "记预算", "execute", key=False),
    EventType.APPROVAL_REQUESTED: Route("executor", "human", "请求确认", "execute", "warn"),
    EventType.APPROVAL_RECEIVED: Route("human", "session", "人工决定", "execute"),
    EventType.APPROVAL_RESOLVED: Route("human", "runner", "授权生效", "execute"),
    EventType.RUN_SUSPENDED: Route("runner", "statemachine", "挂起", "execute", "warn"),
    EventType.RUN_RESUMED: Route("human", "runner", "恢复", "execute", "live"),
    EventType.STEP_INVALIDATED: Route("runner", "verifier", "标记失效", "verify", "warn"),
    EventType.ENV_FINGERPRINTED: Route("runner", "eventlog", "环境指纹", "execute"),
    EventType.RUN_STARTED: Route("session", "runner", "开跑", "execute", "live"),
    EventType.RUN_COMPLETED: Route("reporter", "statemachine", "执行完成", "deliver"),
    EventType.RUN_FAILED: Route("reporter", "statemachine", "执行失败", "deliver", "bad"),
    EventType.RUN_CANCELLED: Route("user", "statemachine", "取消", "deliver", "warn"),
    EventType.RUN_TRANSITION_REJECTED: Route("statemachine", "eventlog", "拒绝留痕", "execute", "bad"),
    EventType.REPORT_RENDERED: Route("reporter", "eventlog", "出报告", "deliver"),
    EventType.ADVICE_DELIVERED: Route("session", "user", "投递", "deliver"),
    EventType.MEMORY_PROPOSED: Route("session", "user", "记忆提议", "deliver", "warn"),
    EventType.MEMORY_RESOLVED: Route("user", "session", "记忆裁决", "deliver"),
    EventType.MODEL_CALLED: Route("session", "model", "调用模型", "plan", "live"),
    # ── PES 三段式（D-PES-001..015）：复用既有部件 id，不新增架构框。
    EventType.CONTEXT_CREATED: Route("user", "session", "建请求容器", "intake"),
    EventType.STAGE_STARTED: Route("session", "runner", "进入阶段", "plan", "live"),
    EventType.STAGE_FINISHED: Route("runner", "session", "阶段收口", "plan", key=False),
    EventType.PLAN_DEGRADED: Route("planner", "session", "规则兜底", "plan", "warn"),
    EventType.PLAN_REVISED: Route("repair", "planner", "有界修订", "plan", "warn"),
    EventType.COMMITMENT_DECIDED: Route("classifier", "repair", "承诺裁决", "execute", "warn"),
    EventType.SUMMARY_RENDERED: Route("reporter", "session", "收口结论", "deliver"),
    EventType.WRITEBACK_COMMITTED: Route("reporter", "eventlog", "写回系统", "deliver"),
}

#: `model.called` 的 purpose → 调用方（事件只是"模型被调用"，调用方在 purpose 里）。
_MODEL_CALLERS: tuple[tuple[str, str, str], ...] = (
    ("router", "router", "intake"),
    ("route", "router", "intake"),
    ("planner", "planner", "plan"),
    ("plan", "planner", "plan"),
    ("repair", "repair", "plan"),
    ("propose", "propose", "deliver"),
    ("advice", "propose", "deliver"),
    ("report", "reporter", "deliver"),
    ("deliver", "reporter", "deliver"),
)

_COMPONENT_IDS = frozenset(component.id for component in COMPONENTS)

#: 组件 id 集合（测试断言"路由只引用存在的部件"）。
component_ids = _COMPONENT_IDS

_MAX_BRIEF = 64


def _clip(text: str, limit: int = _MAX_BRIEF) -> str:
    collapsed = " ".join(text.split())
    return collapsed if len(collapsed) <= limit else collapsed[: limit - 1] + "…"


def _text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    try:
        return json.dumps(value, ensure_ascii=False, default=str)
    except (TypeError, ValueError):
        return str(value)


def component_index() -> dict[str, Component]:
    return {component.id: component for component in COMPONENTS}


def topology() -> dict[str, Any]:
    """右侧部件拓扑与环的静态数据（一次取回，前端缓存）。"""

    return {
        "groups": [{"id": group.id, "label": group.label} for group in GROUPS],
        "components": [
            {
                "id": item.id,
                "label": item.label,
                "short": item.short,
                "group": item.group,
                "layer": item.layer,
            }
            for item in COMPONENTS
        ],
        "phases": [{"id": phase, "label": PHASE_LABEL[phase]} for phase in PHASES],
        "invariants": list(INVARIANTS),
    }


def route_of(event: Event) -> Route:
    """事件的架构边；`model.called` 按 purpose 归到调用方。"""

    base = ROUTES[event.type]
    if event.type is not EventType.MODEL_CALLED:
        return base
    purpose = _text(event.payload.get("purpose")).lower()
    for token, caller, phase in _MODEL_CALLERS:
        if token in purpose:
            return Route(caller, "model", "调用模型", phase, "live")
    return base


def tone_of(event: Event, route: Route) -> str:
    """状态色：只看事件自己说的事实，不做推断。"""

    payload = event.payload
    kind = event.type
    if kind is EventType.STEP_FINISHED:
        return "ok" if payload.get("status") == "ok" else "bad"
    if kind is EventType.STEP_VERIFIED:
        return "ok" if payload.get("result") == "pass" else "bad"
    if kind is EventType.APPROVAL_RESOLVED:
        return "ok" if payload.get("applied") else "warn"
    if kind is EventType.STEP_STATE_CHANGED:
        return {
            "passed": "ok",
            "failed": "bad",
            "stale": "warn",
            "skipped": "off",
            "running": "live",
        }.get(_text(payload.get("to")), "off")
    return route.tone


def _brief_turn(kind: EventType, payload: dict[str, Any]) -> str | None:
    if kind is EventType.TURN_RECEIVED:
        return _clip(f'goal="{_text(payload.get("text"))}"')
    if kind is EventType.INTENT_ROUTED:
        return _clip(f"{_text(payload.get('type'))} · 置信度 {payload.get('confidence')}")
    if kind is EventType.CLARIFY_ASKED:
        return _clip(f"第 {payload.get('round')} 问 · {_text(payload.get('kind'))}")
    return None


def _brief_plan(kind: EventType, payload: dict[str, Any]) -> str | None:
    if kind is EventType.PLAN_PROPOSED:
        version = payload.get("version")
        label = f"草稿 v{version}" if version else "草稿"
        return _clip(f"{label} · attempt {payload.get('attempt')}")
    if kind is EventType.PLAN_REJECTED:
        return _clip(_text(payload.get("summary")) or "草稿不合格")
    if kind is EventType.PLAN_FROZEN:
        steps = (payload.get("plan") or {}).get("steps") or []
        return _clip(f"{len(steps)} 步 · v{payload.get('version')}")
    if kind is EventType.PLAN_AMENDED:
        return _clip(_text(payload.get("reason")) or f"v{payload.get('version')}")
    if kind is EventType.BUDGET_CONSUMED:
        return _clip(f"{_text(payload.get('kind'))} +{payload.get('delta')} = {payload.get('total')}")
    return None


def _brief_step(kind: EventType, payload: dict[str, Any]) -> str | None:
    if kind is EventType.STEP_STARTED:
        return _clip(f"{_text(payload.get('step_id'))} · 第 {payload.get('attempt')} 次")
    if kind is EventType.STEP_FINISHED:
        status = _text(payload.get("status")) or "?"
        code = _text(payload.get("error_code"))
        return _clip(f"{_text(payload.get('step_id'))} · {status}" + (f" · {code}" if code else ""))
    if kind is EventType.STEP_VERIFIED:
        result = _text(payload.get("result")) or "?"
        verification = _text(payload.get("verification"))
        return _clip(f"{_text(payload.get('step_id'))} · {result}" + (f" · {verification}" if verification else ""))
    if kind is EventType.STEP_STATE_CHANGED:
        return _clip(f"{_text(payload.get('step_id'))} · {payload.get('from')}→{payload.get('to')}")
    if kind is EventType.ARTIFACT_WRITTEN:
        return _clip(f"{_text(payload.get('mime'))} · {payload.get('bytes')}B")
    if kind is EventType.APPROVAL_REQUESTED:
        return _clip(f"{_text(payload.get('step_id'))} · 等确认")
    if kind is EventType.APPROVAL_RECEIVED:
        return _clip(_text(payload.get("decision")))
    if kind is EventType.APPROVAL_RESOLVED:
        return _clip(f"{_text(payload.get('decision'))} · applied={payload.get('applied')}")
    return None


def _brief_run(kind: EventType, payload: dict[str, Any]) -> str | None:
    if kind is EventType.RUN_STARTED:
        return _clip(f"kind={payload.get('kind')}")
    if kind is EventType.RUN_SUSPENDED:
        return _clip(f"停在 {payload.get('at_step')}")
    if kind is EventType.RUN_RESUMED:
        return _clip(f"从 seq {payload.get('from_seq')} 续跑")
    if kind is EventType.TURN_ENDED:
        return _clip(f"outcome={payload.get('outcome')}")
    if kind is EventType.RUN_COMPLETED:
        return _clip(_text((payload.get("result") or {}).get("summary")))
    if kind is EventType.RUN_FAILED:
        return _clip(_text(payload.get("reason")))
    if kind is EventType.RUN_CANCELLED:
        return _clip(_text(payload.get("reason")))
    if kind is EventType.MODEL_CALLED:
        return _clip(
            f"{_text(payload.get('purpose'))} · {payload.get('tokens_in')}/{payload.get('tokens_out')} tok "
            f"· {payload.get('duration_ms')}ms"
        )
    if kind is EventType.ADVICE_DELIVERED:
        delivery = payload.get("delivery") or {}
        return _clip(_text(delivery.get("interpretation")) or _text(payload.get("mode")))
    return None


def _brief(event: Event) -> str:
    """一行载荷摘要：只抄事件自己的字段，不补语义。"""

    for resolver in (_brief_turn, _brief_plan, _brief_step, _brief_run):
        text = resolver(event.type, event.payload)
        if text is not None:
            return text
    keys = ("step_id", "path", "name", "reason", "status")
    parts = [_text(event.payload.get(key)) for key in keys if event.payload.get(key)]
    return _clip(" · ".join(part for part in parts if part))


def _payload_bytes(payload: dict[str, Any]) -> int:
    encoded = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return len(encoded.encode("utf-8"))


def flow_rows(events: Iterable[Event]) -> list[dict[str, Any]]:
    """窗口内事件 → 流表行（seq 升序；间隔是相邻事件的时间差，不是延迟）。"""

    rows: list[dict[str, Any]] = []
    previous_at: float | None = None
    for event in sorted(events, key=lambda item: item.seq):
        route = route_of(event)
        row = {
            "seq": event.seq,
            "at": event.at,
            "type": event.type.value,
            "phase": route.phase,
            "src": route.src,
            "dst": route.dst,
            "verb": route.verb,
            "tone": tone_of(event, route),
            "brief": _brief(event),
            "bytes": _payload_bytes(event.payload),
            "delta_ms": None if previous_at is None else int(round((event.at - previous_at) * 1000)),
            "key": route.key,
        }
        previous_at = event.at
        rows.append(row)
    return rows


def turn_window(events: Iterable[Event], run_id: str) -> list[Event]:
    """一条 run 所属 turn 的事件窗口（含受理/计划/交付）。

    run 作用域会让环的前两相永远空：`turn.received` / `intent.routed` /
    `plan.proposed` 都在 run 创建前发出。窗口规则：

    - 起点 = run 首个事件之前最近的一条 `turn.received`（缺则从 run 起）；
    - 终点 = run 末个事件之后的第一条 `turn.ended`（缺则到窗口末尾）；
    - 下一条 `turn.received` 是硬边界：挂起期间用户开了新 turn 时，不把
      下一轮事件算进来。
    """

    ordered = sorted(events, key=lambda item: item.seq)
    run_positions = [index for index, event in enumerate(ordered) if payload_run_id(event) == run_id]
    if not run_positions:
        return []
    first_run, last_run = run_positions[0], run_positions[-1]
    session_id = ordered[first_run].session_id
    session_positions = [index for index, event in enumerate(ordered) if event.session_id == session_id]

    start = first_run
    for index in session_positions:
        if index > first_run:
            break
        if ordered[index].type is EventType.TURN_RECEIVED:
            start = index

    stop = len(ordered)
    for index in session_positions:
        if index <= last_run:
            continue
        if ordered[index].type is EventType.TURN_RECEIVED:
            stop = index
            break

    end = stop - 1
    for index in session_positions:
        if last_run < index < stop and ordered[index].type is EventType.TURN_ENDED:
            end = index
            break

    window = ordered[start : end + 1]
    return [event for event in window if event.session_id == session_id]


def goal_of(window: Iterable[Event]) -> str:
    """本 turn 的用户原话（`turn.received.text` 本来就在事件里）。"""

    for event in window:
        if event.type is EventType.TURN_RECEIVED:
            text = event.payload.get("text")
            if isinstance(text, str) and text.strip():
                return text.strip()
    return ""


__all__ = [
    "COMPONENTS",
    "GROUPS",
    "INVARIANTS",
    "PHASES",
    "PHASE_LABEL",
    "ROUTES",
    "Component",
    "Route",
    "component_ids",
    "component_index",
    "flow_rows",
    "goal_of",
    "route_of",
    "tone_of",
    "topology",
    "turn_window",
]
