"""B10 · run 身份只有一个真源：payload。

`Event.run_id` 列与 `payload["run_id"]` 双份身份会在三点分叉：
写入校验（validate_draft 只查必填）、store 过滤/owner/终态守卫（读列）、
fold 建 run 与 eval 骨架（读 payload）。D 方案删列，让 payload 成为唯一身份，
从而使身份进入 digest 的覆盖范围。

本文件钉住四个不变量：
1. Writer 给所有带 run_id 的事件注入 payload 身份；
2. store 的 run 过滤读认 payload，不认列；
3. 被拒事件也带 payload 身份，终态守卫认同一身份；
4. 直接改 payload 里的身份会破坏哈希链。
"""

from __future__ import annotations

import json
import sqlite3

from jagent.contracts import EventDraft, EventType, Plan, Step, plan_to_dict

from .conftest import RUN_ID, Harness


def test_writer_injects_run_id_into_every_run_scoped_payload(harness: Harness) -> None:
    """Given 一个非 RUN_STARTED 的 run 级事件，When Writer 写出，
    Then payload 自带 run_id——读侧不再需要第二份列身份。"""
    plan = Plan(steps=(Step(id="s1", tool="probe", verify=None),))
    event = harness.writer.emit(
        EventType.PLAN_FROZEN,
        {"plan": plan_to_dict(plan), "plan_hash": "frozen", "version": 1},
        run_id=RUN_ID,
    )
    assert event.payload["run_id"] == RUN_ID


def test_store_filters_run_by_payload_identity(harness: Harness) -> None:
    """Given 草稿只在 payload 里带 run_id（列为空），When 按 run 过滤读，
    Then 返回这条事件——过滤与写入使用同一个身份来源。"""
    event = harness.store.append(
        [
            EventDraft(
                EventType.RUN_STARTED,
                {"run_id": RUN_ID, "kind": "execute", "env": {}},
                "s_b10",
            )
        ]
    )[0]

    assert harness.store.read(run_id=RUN_ID) == [event]
    assert harness.store.read(run_id="run_other") == []


def test_rejected_event_carries_payload_identity(harness: Harness) -> None:
    """Given run 已终态，When 再写 run 级事件，
    Then 改写成的拒绝事件也带 payload 身份，守卫与重放读同一字段。"""
    plan = Plan(steps=(Step(id="s1", tool="probe", verify=None),))
    harness.writer.emit(
        EventType.RUN_STARTED,
        {"run_id": RUN_ID, "kind": "execute", "env": {}},
        run_id=RUN_ID,
    )
    harness.writer.emit(
        EventType.PLAN_FROZEN,
        {"plan": plan_to_dict(plan), "plan_hash": "frozen", "version": 1},
        run_id=RUN_ID,
    )
    harness.writer.emit(
        EventType.RUN_COMPLETED,
        {"result": {"run_id": RUN_ID, "verdict": "completed", "summary": "done"}},
        run_id=RUN_ID,
    )

    rejected = harness.writer.emit(
        EventType.PLAN_FROZEN,
        {"plan": plan_to_dict(plan), "plan_hash": "again", "version": 2},
        run_id=RUN_ID,
    )

    assert rejected.type is EventType.RUN_TRANSITION_REJECTED
    assert rejected.payload["run_id"] == RUN_ID


def test_tampering_with_payload_run_id_breaks_the_chain(harness: Harness) -> None:
    """Given 一条 payload 带 run_id 的事件，When 外部直接改 payload 里的身份，
    Then 任何读都抛 TamperedHistoryError——身份受 digest 保护。"""
    harness.writer.emit(
        EventType.RUN_STARTED,
        {"run_id": RUN_ID, "kind": "execute", "env": {}},
        run_id=RUN_ID,
    )

    conn = sqlite3.connect(harness.db_path)
    try:
        row = conn.execute("SELECT payload FROM events WHERE seq = 1").fetchone()
        payload = json.loads(row[0])
        payload["run_id"] = "run_forged"
        conn.execute(
            "UPDATE events SET payload = ? WHERE seq = 1",
            (json.dumps(payload, ensure_ascii=False, sort_keys=True),),
        )
        conn.commit()
    finally:
        conn.close()

    try:
        harness.store.read()
    except Exception:
        return
    raise AssertionError("payload 身份被篡改后哈希链仍校验通过")
