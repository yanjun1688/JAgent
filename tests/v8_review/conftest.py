"""v8_review 共用夹具：事件底座 + ``known_bug`` → strict xfail 接线。

只装配公开契约（contracts / fold / store / writer），不复制被测逻辑，
也不 monkeypatch 生产实现（除显式用于制造确定性并发交错的时间点）。

约定与 v8_redteam/conftest.py 保持一致：``pyproject`` 注册了 ``known_bug``
marker 但没有 hook 把它接到 pytest 的 xfail 机制，这里补上；strict=True
保证"修好却没删标记"会以 XPASS 显式报错。
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import pytest

from jagent.contracts import Event, EventType, Plan, plan_to_dict
from jagent.harness.fold import World
from jagent.harness.store import EventStore
from jagent.harness.writer import Writer


def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    for item in items:
        marker = item.get_closest_marker("known_bug")
        if marker is None or item.get_closest_marker("xfail") is not None:
            continue
        reason = str(marker.kwargs.get("reason") or "known bug")
        marker_id = marker.kwargs.get("id")
        if marker_id:
            reason = f"[{marker_id}] {reason}"
        item.add_marker(pytest.mark.xfail(strict=True, reason=reason))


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
            if event.type is event_type and (run_id is None or event.run_id == run_id)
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
            "plan": plan_to_dict(plan) if plan is not None else
                {"steps": [], "version": 1, "then": None, "evidence_requires": []},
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
    return Event(
        event_id=f"legacy-{seq}",
        seq=seq,
        type=event_type,
        payload=payload,
        session_id=session_id,
        run_id=run_id,
        step_id=None,
        at=at,
    )
