"""v8_review 共用夹具：事件底座。

只装配公开契约（contracts / fold / store / writer），不复制被测逻辑，
也不 monkeypatch 生产实现（除显式用于制造确定性并发交错的时间点）。

历史：本目录曾用 known_bug → strict xfail 接线；49 条评审缺陷转正后
该 hook 已移除。若将来新增已知缺陷，恢复 v8_redteam/conftest.py 的同款 hook。
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import pytest

from jagent.contracts import Event, EventType, Plan, payload_run_id, plan_to_dict
from jagent.harness.fold import World
from jagent.harness.store import EventStore
from jagent.harness.writer import Writer


@dataclass
class Harness:
    root: Path
    ws: Path
    store: EventStore
    world: World
    writer: Writer
    db_path: Path

    def events(self) -> list[Event]:
        return self.store.read()

    def of_type(self, event_type: EventType, run_id: str | None = None) -> list[Event]:
        return [
            event
            for event in self.events()
            if event.type is event_type and (run_id is None or payload_run_id(event) == run_id)
        ]


@pytest.fixture()
def harness(tmp_path: Path):
    store = EventStore(tmp_path / "events.db")
    world = World()
    ws = tmp_path / "ws"
    ws.mkdir()
    item = Harness(
        root=tmp_path,
        ws=ws,
        store=store,
        world=world,
        writer=Writer(store, world, "s_review"),
        db_path=tmp_path / "events.db",
    )
    yield item
    store.close()


def start_run(writer: Writer, run_id: str = "r1", plan: Plan | None = None) -> None:
    """把一个 run 推进到 ``running``（RUN_STARTED → PLAN_FROZEN）。"""
    writer.emit(
        EventType.RUN_STARTED,
        {"run_id": run_id, "kind": "execute", "env": {}},
        run_id=run_id,
    )
    writer.emit(
        EventType.PLAN_FROZEN,
        {
            "plan": plan_to_dict(plan)
            if plan is not None
            else {"steps": [], "version": 1, "then": None, "evidence_requires": []},
            "plan_hash": "frozen",
            "version": 1,
        },
        run_id=run_id,
    )


def raw_event(
    *,
    event_type: EventType,
    payload: dict,
    run_id: str = "r1",
    session_id: str = "s_review",
    seq: int = 1,
    at: float = 0.0,
) -> Event:
    """构造一条绕过 Writer 的历史 Event，用于直接喂给 fold 重放。"""
    full_payload = {**payload, "run_id": run_id} if run_id else dict(payload)
    return Event(
        event_id=f"legacy-{seq}",
        seq=seq,
        type=event_type,
        payload=full_payload,
        session_id=session_id,
        step_id=None,
        at=at,
    )
