"""契约一致性守卫（PES 版）。

V8 归档时带走了 `tests/v8_arch` 的两条"钉住"测试（事件枚举 ↔ REQUIRED_FIELDS ↔
架构路由表）。这条测试把其中仍然有意义的一半接回来：

1. 每个 `EventType` 都必须有 `REQUIRED_FIELDS`（否则写入期校验会静默放行）；
2. 每个 `EventType` 要么被 `pes/projection.py` 投影，要么在**已废弃清单**里显式登记。

第 2 条的意图是"强迫登记"：新增事件如果既不投影、也不登记，测试就红，
避免出现"事件写了但视图看不见"的静默缺口。
"""

from __future__ import annotations

import ast
from pathlib import Path

from jagent.contracts import REQUIRED_FIELDS, EventType
import jagent.pes.projection as projection_module

#: 仍在 `EventType` 里的 V8 事件。它们由 `fold`/`writer` 处理（内核复用），
#: 但 PES 的请求视图不投影它们。清理它们需要同时改 fold/writer，属下一步。
DEPRECATED_V8_EVENTS: frozenset[EventType] = frozenset(
    {
        EventType.TURN_RECEIVED,
        EventType.INTENT_ROUTED,
        EventType.INTENT_CONFIRMED,
        EventType.SLOT_UPDATED,
        EventType.TURN_ENDED,
        EventType.PLAN_AMENDED,
        EventType.STEP_STATE_CHANGED,
        EventType.STEP_FINGERPRINTED,
        EventType.STEP_INVALIDATED,
        EventType.ENV_FINGERPRINTED,
        EventType.ADVICE_DELIVERED,
        EventType.MEMORY_PROPOSED,
        EventType.MEMORY_RESOLVED,
        # V8 的模板报告事件；PES 用 `summary.rendered` 取代它。
        EventType.REPORT_RENDERED,
    }
)

#: PES 自己新增的事件（用于自检：它们必须都在投影里被处理）。
PES_EVENTS: frozenset[EventType] = frozenset(
    {
        EventType.CONTEXT_CREATED,
        EventType.STAGE_STARTED,
        EventType.STAGE_FINISHED,
        EventType.PLAN_DEGRADED,
        EventType.PLAN_REVISED,
        EventType.COMMITMENT_DECIDED,
        EventType.SUMMARY_RENDERED,
        EventType.WRITEBACK_COMMITTED,
    }
)


def _projected_event_names() -> set[str]:
    """静态扫 `pes/projection.py` 里出现的 `EventType.X`。"""
    path = Path(projection_module.__file__)
    tree = ast.parse(path.read_text(encoding="utf-8-sig"))
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) and node.value.id == "EventType":
            names.add(node.attr)
    return names


def test_every_event_type_declares_required_fields() -> None:
    assert set(REQUIRED_FIELDS) == set(EventType), (
        set(EventType) - set(REQUIRED_FIELDS),
        set(REQUIRED_FIELDS) - set(EventType),
    )


def test_every_event_is_projected_or_explicitly_deprecated() -> None:
    projected = _projected_event_names()
    unhandled = [event.name for event in EventType if event.name not in projected and event not in DEPRECATED_V8_EVENTS]
    assert not unhandled, f"事件既未投影、也未登记为已废弃：{sorted(unhandled)}"


def test_pes_events_are_all_projected() -> None:
    projected = _projected_event_names()
    missing = sorted(event.name for event in PES_EVENTS if event.name not in projected)
    assert not missing, f"PES 事件未进投影：{missing}"
