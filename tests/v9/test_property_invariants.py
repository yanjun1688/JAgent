"""Property-based tests (Hypothesis) pinning core invariants and fixed bug classes."""

from __future__ import annotations

import json
import sqlite3
import tempfile
from pathlib import Path
from typing import Any

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from jagent.pes.compat import messages_page, runs_page
from jagent.pes.config import Budget
from jagent.pes.contracts import EventDraft, EventType, payload_run_id
from jagent.pes.conversation_memory import ConversationTurn, format_conversation_digest
from jagent.pes.eval_service import validate_eval_run_id
from jagent.pes.harness.executor import _bounded_data, _jsonable
from jagent.pes.harness.sandbox import check_command
from jagent.pes.harness.store import EventStore, SeqConflictError, TamperedHistoryError
from jagent.pes.harness.writer import RUN_TERMINAL, Writer
from jagent.pes.projection import project
from jagent.pes.reference_path import Policy, Reference, ValueNode, parse_reference, walk
from jagent.pes.skill_packages import sanitize_skill_id


def _new_store(tmp_path: Path, name: str) -> EventStore:
    p = tmp_path / name
    if p.exists():
        p.unlink()
    return EventStore(p)


@given(
    ops=st.lists(
        st.tuples(
            st.integers(min_value=0, max_value=1),
            st.sampled_from(["step_start", "cancel", "fail", "plan"]),
        ),
        min_size=1,
        max_size=15,
    )
)
@settings(max_examples=35, deadline=None)
def test_prop_writer_multi_writer_terminal_absorption(ops: list[tuple[int, str]]) -> None:
    with tempfile.TemporaryDirectory() as td:
        store = _new_store(Path(td), "writer.db")
        try:
            req_id = "req_prop"
            w0 = Writer(store, "s_prop")
            w0.emit(EventType.RUN_STARTED, {"run_id": req_id, "text": "g", "kind": "request", "env": {}})
            w0.emit(
                EventType.PLAN_FROZEN,
                {
                    "plan": {"version": 1, "steps": [{"id": "t1", "tool": "fs.list", "args": {}}]},
                    "version": 1,
                    "plan_hash": "h1",
                },
                run_id=req_id,
            )
            w1 = Writer.from_events(store, store.read(run_id=req_id))
            writers = (w0, w1)

            for idx, (w_idx, op) in enumerate(ops):
                w = writers[w_idx]
                if op == "step_start":
                    w.emit(
                        EventType.STEP_STARTED,
                        {"step_id": "t1", "attempt": idx + 1, "idempotency_key": f"k{idx}"},
                        run_id=req_id,
                        step_id="t1",
                    )
                elif op == "cancel":
                    w.emit(EventType.RUN_CANCELLED, {"reason": "stop"}, run_id=req_id)
                elif op == "fail":
                    w.emit(EventType.RUN_FAILED, {"reason": "boom"}, run_id=req_id)
                else:
                    w.emit(
                        EventType.PLAN_FROZEN,
                        {"plan": {"version": 1, "steps": []}, "version": 1, "plan_hash": "h2"},
                        run_id=req_id,
                    )

            events = store.read(run_id=req_id)
            seen_terminal = False
            for ev in events:
                if seen_terminal:
                    assert ev.type is EventType.RUN_TRANSITION_REJECTED
                elif ev.type.value in RUN_TERMINAL:
                    seen_terminal = True
        finally:
            store.close()


@given(
    payload=st.text(
        alphabet=st.characters(blacklist_categories=("Cs",), blacklist_characters="\x00"),
        min_size=1,
        max_size=24,
    )
)
@settings(max_examples=60, deadline=None)
def test_prop_sandbox_blocks_quote_escape_backtick_and_fd_dup(payload: str) -> None:
    with tempfile.TemporaryDirectory() as td:
        tmp_path = Path(td)
        safe_bin = "whoami"
        assert not check_command(f'echo "a\\" " ; {safe_bin} # {payload}"', tmp_path).ok
        assert not check_command(f'echo "`{safe_bin}`"', tmp_path).ok
        assert not check_command("echo hi >&/etc/passwd", tmp_path).ok
        assert not check_command('python -Ic "print(1)"', tmp_path).ok
        assert not check_command("node --eval=\"fs.rmSync('x')\"", tmp_path).ok


@given(
    count=st.integers(min_value=1, max_value=8),
    bad_float=st.sampled_from([float("nan"), float("inf"), float("-inf")]),
)
@settings(max_examples=30, deadline=None)
def test_prop_store_seq_cas_nan_and_tamper(count: int, bad_float: float) -> None:
    with tempfile.TemporaryDirectory() as td:
        tmp_path = Path(td)
        store = _new_store(tmp_path, "store.db")
        try:
            for i in range(count):
                ev = store.append(
                    [
                        EventDraft(
                            EventType.RUN_STARTED,
                            {"run_id": f"r{i}", "text": "g", "kind": "request", "env": {}},
                            "s1",
                        )
                    ],
                    expected_seq=i,
                )[0]
                assert ev.seq == i + 1

            with pytest.raises(SeqConflictError):
                store.append(
                    [
                        EventDraft(
                            EventType.RUN_STARTED,
                            {"run_id": "rx", "text": "g", "kind": "request", "env": {}},
                            "s1",
                        )
                    ],
                    expected_seq=count + 10,
                )

            with pytest.raises(ValueError):
                store.append(
                    [
                        EventDraft(
                            EventType.RUN_STARTED,
                            {"run_id": "rn", "val": bad_float, "kind": "request", "env": {}},
                            "s1",
                        )
                    ]
                )

            events = store.read()
            assert [e.seq for e in events] == list(range(1, count + 1))
            store.close()

            conn = sqlite3.connect(str(tmp_path / "store.db"))
            conn.execute("UPDATE events SET payload = '{\"tampered\":true}' WHERE seq = 1")
            conn.commit()
            conn.close()

            store2 = EventStore(tmp_path / "store.db")
            try:
                with pytest.raises(TamperedHistoryError):
                    store2.read(run_id=payload_run_id(events[0]))
            finally:
                store2.close()
        finally:
            store.close()


@given(
    art_ids=st.lists(st.from_regex(r"art_[a-z0-9]{1,8}", fullmatch=True), min_size=1, max_size=6, unique=True),
    drop_step=st.booleans(),
)
@settings(max_examples=40, deadline=None)
def test_prop_projection_invariants_and_artifact_order(art_ids: list[str], drop_step: bool) -> None:
    with tempfile.TemporaryDirectory() as td:
        store = _new_store(Path(td), "proj.db")
        try:
            w = Writer(store, "s_proj")
            req_id = "req_proj"
            w.emit(EventType.RUN_STARTED, {"run_id": req_id, "text": "g", "kind": "request", "env": {}})
            w.emit(
                EventType.PLAN_FROZEN,
                {
                    "plan": {"version": 1, "steps": [{"id": "t1", "tool": "fs.read", "args": {}}]},
                    "version": 1,
                    "plan_hash": "h1",
                },
                run_id=req_id,
            )
            w.emit(
                EventType.STEP_STARTED,
                {"step_id": "t1", "attempt": 1, "idempotency_key": "k1"},
                run_id=req_id,
                step_id="t1",
            )
            for aid in art_ids:
                w.emit(
                    EventType.ARTIFACT_WRITTEN,
                    {"artifact_id": aid, "sha256": "0" * 64, "bytes": 1, "mime": "text/plain"},
                    run_id=req_id,
                    step_id="t1",
                )
            w.emit(
                EventType.STEP_FINISHED,
                {"step_id": "t1", "status": "ok", "artifact_refs": art_ids},
                run_id=req_id,
                step_id="t1",
            )
            steps_v2 = [] if drop_step else [{"id": "t1", "tool": "fs.read", "args": {"x": 1}}]
            w.emit(
                EventType.PLAN_REVISED,
                {
                    "kind": "replan",
                    "plan": {"version": 2, "steps": steps_v2},
                    "version": 2,
                    "plan_hash": "h2",
                    "invalidated": ["t1"],
                },
                run_id=req_id,
            )
            view = project(store.read(run_id=req_id))
            assert len(view.step_order) == len(view.steps)
            assert set(view.step_order) == set(view.steps.keys())
            assert "t1" not in view.passed_steps()
            assert list(view.steps["t1"].artifacts) == art_ids
        finally:
            store.close()


@given(
    seg=st.text(
        alphabet=st.characters(whitelist_categories=("L", "N"), min_codepoint=32, max_codepoint=126),
        min_size=1,
        max_size=10,
    ),
    val=st.one_of(st.integers(), st.text(max_size=20), st.lists(st.integers(), max_size=4)),
)
@settings(max_examples=80)
def test_prop_reference_path_roundtrip_and_strict_totality(seg: str, val: Any) -> None:
    ref = Reference("t1", (seg,))
    parsed = parse_reference(ref.text)
    assert parsed == ref

    doc = {seg: val}
    res = walk(ValueNode(doc), (seg,), policy=Policy.STRICT)
    assert res is not None
    assert res.value == val


@given(
    raw=st.recursive(
        st.none() | st.booleans() | st.integers() | st.floats() | st.text(max_size=20),
        lambda children: st.lists(children, max_size=4) | st.dictionaries(st.text(max_size=8), children, max_size=4),
        max_leaves=12,
    ),
    limit=st.integers(min_value=2, max_value=300),
)
@settings(max_examples=80)
def test_prop_executor_jsonable_and_bounded_data(raw: Any, limit: int) -> None:
    safe = _jsonable(raw)
    json.dumps(safe, allow_nan=False)
    bounded, _ = _bounded_data(
        safe if isinstance(safe, dict) else {"v": safe},
        Budget(observation_data_total_chars=limit),
    )
    assert len(json.dumps(bounded, ensure_ascii=False, separators=(",", ":"))) <= limit


@given(
    n_turns=st.integers(min_value=0, max_value=8),
    recent_turns=st.integers(min_value=-3, max_value=5),
    max_chars=st.integers(min_value=1, max_value=500),
)
@settings(max_examples=60)
def test_prop_conversation_memory_bounds(n_turns: int, recent_turns: int, max_chars: int) -> None:
    turns = [
        ConversationTurn(request_id=f"r{i}", user_text=f"u{i}" * 10, assistant_text=f"a{i}" * 10, end_seq=(i + 1) * 2)
        for i in range(n_turns)
    ]
    digest = format_conversation_digest(None, turns, recent_turns=recent_turns, max_chars=max_chars)
    assert len(digest) <= max_chars
    if recent_turns <= 0:
        assert digest == ""


@given(
    raw_id=st.text(max_size=80),
    limit=st.integers(min_value=-10, max_value=0),
)
@settings(max_examples=60)
def test_prop_skills_eval_compat_bounds(raw_id: str, limit: int) -> None:
    sid = sanitize_skill_id(raw_id)
    assert 1 <= len(sid) <= 48
    assert "/" not in sid and "\\" not in sid and ".." not in sid

    for bad in ("../x", "C:evil", "a\x00b", ""):
        with pytest.raises(ValueError):
            validate_eval_run_id(bad)

    assert messages_page({}, session_id="s1", limit=limit) == {"messages": []}
    assert runs_page({}, limit=limit) == {"runs": []}
