"""预算记账：budget.consumed 的 delta 必须从事件重放累加（D-081）。

跨进程两个 Writer 各持一份旧投影时，若 fold 只认事件里的绝对 total，
后写者会把先写者的增量覆盖掉；账本里的 delta 才是唯一真相。
"""

from __future__ import annotations

from pathlib import Path

from jagent.contracts import EventType
from jagent.harness.fold import World, fold
from jagent.harness.store import EventStore
from jagent.harness.writer import Writer


def test_budget_accumulates_deltas_from_stale_projections(tmp_path: Path) -> None:
    """Given 两个共享账本但各持旧投影的 Writer，
    When 两者各记一次 steps=+1，
    Then 从账本重放的预算是 2，而不是后者覆盖前者后的 1。"""
    path = tmp_path / "events.db"
    store_a = EventStore(path)
    store_b = EventStore(path)
    writer_a = Writer(store_a, World(), "s_a")
    writer_b = Writer(store_b, World(), "s_b")
    run_id = "run_budget"
    try:
        writer_a.emit(
            EventType.RUN_STARTED,
            {"run_id": run_id, "kind": "execute", "env": {"git_commit": "t", "config_hash": "t"}},
            run_id=run_id,
        )
        writer_b.world = fold(store_b.read())
        writer_a.budget(run_id, "steps")
        writer_b.budget(run_id, "steps")

        replayed = fold(store_a.read())
        assert replayed.runs[run_id].budget["steps"] == 2.0
        deltas = [e.payload["delta"] for e in store_a.read() if e.type is EventType.BUDGET_CONSUMED]
        assert deltas == [1.0, 1.0]
    finally:
        store_a.close()
        store_b.close()
