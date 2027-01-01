"""Property-based tests (Hypothesis) pinning core invariants and fixed bug classes."""

from __future__ import annotations

import sqlite3
import tempfile
from pathlib import Path

import httpx
import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from jagent.pes.analytics import _summary_to_str
from jagent.pes.api_studio_runner import _redact, _resolve_openapi_path_params, _subst_vars, build_execution_plan
from jagent.pes.compat import messages_page, runs_page
from jagent.pes.contracts import EventDraft, EventType, payload_run_id
from jagent.pes.context.assembler import ContextAssembler
from jagent.pes.context.compaction import CompactionService
from jagent.pes.context.log_store import ContextLogStore
from jagent.pes.context.models import PromptSection
from jagent.pes.context.registry import render_prompt
from jagent.pes.copilot.engine import CopilotEngine, _derive_session_title, guard_final_reply
from jagent.pes.copilot.fs_tools import resolve_safe_path
from jagent.pes.copilot.tools import CopilotToolRegistry
from jagent.pes.harness.sandbox import check_command
from jagent.pes.harness.store import EventStore, SeqConflictError, TamperedHistoryError
from jagent.pes.harness.writer import RUN_TERMINAL, Writer
from jagent.pes.llm_providers import _mask_key
from jagent.pes.ops.docker_adapter import validate_compose_path
from jagent.pes.ops.models import IncidentStatus, assert_incident_transition
from jagent.pes.ops.monitor import ProactiveMonitor
from jagent.pes.ops.ports import RuntimeCommandResult
from jagent.pes.ops.store import OpsStore
from jagent.pes.ops.telemetry import diff_openapi_operations
from jagent.pes.ports import ModelReply
from jagent.pes.projection import project


class _TinySummaryModel:
    def complete(self, **kwargs: object) -> ModelReply:
        return ModelReply(text="short summary")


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


@given(limit=st.integers(min_value=-10, max_value=0))
@settings(max_examples=30)
def test_prop_compat_bounds(limit: int) -> None:
    assert messages_page({}, session_id="s1", limit=limit) == {"messages": []}
    assert runs_page({}, limit=limit) == {"runs": []}


@given(
    rel=st.sampled_from(["../evil.yml", "../../etc/passwd", "/abs/outside.yml", "sub/../../escape.yml"]),
)
@settings(max_examples=20)
def test_prop_validate_compose_path_rejects_traversal(rel: str) -> None:
    with tempfile.TemporaryDirectory() as td:
        ws = Path(td) / "ws"
        ws.mkdir()
        (ws / "docker-compose.yml").write_text("services: {}\n", encoding="utf-8")
        with pytest.raises(ValueError):
            validate_compose_path(ws, rel)


@given(
    seq=st.lists(st.sampled_from(list(IncidentStatus)), min_size=1, max_size=12),
)
@settings(max_examples=60)
def test_prop_incident_state_machine_safety(seq: list[IncidentStatus]) -> None:
    cur = IncidentStatus.OPEN
    for nxt in seq:
        try:
            assert_incident_transition(cur, nxt)
            cur = nxt
        except ValueError:
            assert cur in set(IncidentStatus)


@given(
    ops_a=st.lists(
        st.tuples(st.sampled_from(["GET", "POST", "PUT", "DELETE"]), st.from_regex(r"/[a-z]{1,6}", fullmatch=True)),
        max_size=8,
    ),
    ops_b=st.lists(
        st.tuples(st.sampled_from(["GET", "POST", "PUT", "DELETE"]), st.from_regex(r"/[a-z]{1,6}", fullmatch=True)),
        max_size=8,
    ),
)
@settings(max_examples=60)
def test_prop_diff_openapi_symmetry_and_reflexivity(ops_a: list[tuple[str, str]], ops_b: list[tuple[str, str]]) -> None:
    a = [{"method": m, "path": p} for m, p in ops_a]
    b = [{"method": m, "path": p} for m, p in ops_b]
    self_diff = diff_openapi_operations(a, a)
    assert self_diff["has_drift"] is False
    assert self_diff["added"] == [] and self_diff["removed"] == []

    ab = diff_openapi_operations(a, b)
    ba = diff_openapi_operations(b, a)
    assert ab["added"] == ba["removed"]
    assert ab["removed"] == ba["added"]


@given(
    status_or_err=st.sampled_from(["connect_error", "timeout", "bad_yaml", "os_error"]),
)
@settings(max_examples=20)
def test_prop_drift_never_raises_unhandled_500_class_errors(status_or_err: str) -> None:
    class _Rt:
        def compose_up(self, *a: object, **kw: object) -> RuntimeCommandResult:
            return RuntimeCommandResult(True, 0, "", "")

        def compose_down(self, *a: object, **kw: object) -> RuntimeCommandResult:
            return RuntimeCommandResult(True, 0, "", "")

        def compose_restart(self, *a: object, **kw: object) -> RuntimeCommandResult:
            return RuntimeCommandResult(True, 0, "", "")

        def container_status(self, *a: object, **kw: object) -> RuntimeCommandResult:
            return RuntimeCommandResult(True, 0, "", "")

        def container_logs(self, *a: object, **kw: object) -> RuntimeCommandResult:
            return RuntimeCommandResult(True, 0, "", "")

        def exec_in_container(self, *a: object, **kw: object) -> RuntimeCommandResult:
            return RuntimeCommandResult(True, 0, "", "")

    class _Tel:
        def probe_http(self, url: str, *, timeout_s: float = 5.0) -> dict[str, object]:
            return {"ok": False}

        def fetch_schema(self, url: str, *, timeout_s: float = 10.0) -> str:
            if status_or_err == "connect_error":
                raise httpx.ConnectError("refused")
            if status_or_err == "timeout":
                raise httpx.ReadTimeout("timeout")
            if status_or_err == "os_error":
                raise OSError("network down")
            return "not: valid: openapi: ]["

    with tempfile.TemporaryDirectory() as td:
        ws = Path(td) / "ws"
        ws.mkdir()
        (ws / "docker-compose.yml").write_text("services: {}\n", encoding="utf-8")
        store = OpsStore(Path(td) / "ops")
        svc = store.create_service(name="s", workspace_path=str(ws), openapi_url="http://127.0.0.1:8100/api/schema/")
        mon = ProactiveMonitor(store=store, runtime=_Rt(), telemetry=_Tel())
        with pytest.raises(ValueError, match="无法拉取线上 OpenAPI 契约"):
            mon.check_schema_drift(svc.service_id)


@given(
    segments=st.lists(st.from_regex(r"[a-z]{1,6}|\{[a-z_]{1,8}\}", fullmatch=True), min_size=1, max_size=5),
    val=st.from_regex(r"[a-z0-9]{1,8}", fullmatch=True),
)
@settings(max_examples=80)
def test_prop_path_params_leave_no_braces(segments: list[str], val: str) -> None:
    path = "/" + "/".join(segments)
    resolved = _resolve_openapi_path_params(path, {"id": val, "item_id": val})
    assert "{" not in resolved and "}" not in resolved


@given(
    cases_spec=st.lists(
        st.tuples(
            st.sampled_from(["c1", "c2", "c1", ""]),
            st.sampled_from(["GET", "POST", "PUT", "PATCH", "DELETE"]),
            st.booleans(),
            st.lists(st.sampled_from(["c1", "c2", "missing"]), max_size=2),
        ),
        min_size=1,
        max_size=10,
    ),
)
@settings(max_examples=80)
def test_prop_plan_preserves_all_enabled_cases_and_write_gate(
    cases_spec: list[tuple[str, str, bool, list[str]]],
) -> None:
    cases = [
        {
            "id": cid,
            "method": method,
            "path": "/x",
            "is_write": False,
            "enabled": enabled,
            "depends_on": deps,
        }
        for cid, method, enabled, deps in cases_spec
    ]
    enabled_cnt = sum(1 for c in cases if c["enabled"])
    steps = build_execution_plan(cases, base_url="http://127.0.0.1:8100", require_write_approval=True)
    assert len(steps) == enabled_cnt
    for s in steps:
        if s["method"] in ("POST", "PUT", "PATCH", "DELETE"):
            assert s["is_write"] is True
            assert s["needs_approval"] is True


@given(
    secret=st.text(alphabet=st.characters(min_codepoint=33, max_codepoint=126), min_size=12, max_size=40),
    var_val=st.from_regex(r"[a-z0-9]{2,12}", fullmatch=True),
)
@settings(max_examples=60)
def test_prop_secret_redaction_and_subst_vars(secret: str, var_val: str) -> None:
    assert secret not in _mask_key(secret)
    assert secret not in _redact(f"error: {secret} failed", [secret])
    substituted = _subst_vars({"a": "{{tok}}", "b": ["x-{{tok}}"]}, {"tok": var_val})
    assert substituted == {"a": var_val, "b": [f"x-{var_val}"]}


@given(
    names=st.lists(st.from_regex(r"svc_[a-z0-9]{1,8}", fullmatch=True), min_size=1, max_size=6, unique=True),
)
@settings(max_examples=30, deadline=None)
def test_prop_ops_store_write_through_matches_disk(names: list[str]) -> None:
    with tempfile.TemporaryDirectory() as td:
        ws = Path(td) / "ws"
        ws.mkdir()
        (ws / "docker-compose.yml").write_text("services: {}\n", encoding="utf-8")
        ops_dir = Path(td) / "ops"
        store1 = OpsStore(ops_dir)
        for idx, name in enumerate(names):
            svc = store1.create_service(name=name, workspace_path=str(ws))
            if idx % 2 == 1:
                store1.delete_service(svc.service_id)
        store2 = OpsStore(ops_dir)
        assert [s.to_dict() for s in store1.list_services()] == [s.to_dict() for s in store2.list_services()]


@given(
    dyn_a=st.text(min_size=1, max_size=30),
    dyn_b=st.text(min_size=1, max_size=30),
)
@settings(max_examples=50)
def test_prop_dsh_prefix_hash_invariant_under_dynamic_suffix(dyn_a: str, dyn_b: str) -> None:
    sections = [
        PromptSection(name="harness:id", order=-1000, template="Static Core", is_dynamic=False),
        PromptSection(name="dyn:tail", order=2000, template="Dyn={{dyn}}", is_dynamic=True),
    ]
    r1 = render_prompt(sections, {"dyn": dyn_a})
    r2 = render_prompt(sections, {"dyn": dyn_b})
    assert r1.prefix_hash == r2.prefix_hash


@given(
    bad_var=st.sampled_from(["__class__", "__dict__", "constructor", "prototype", "__proto__", "unknown_x"]),
)
@settings(max_examples=20)
def test_prop_dsh_render_prompt_fail_closed_on_invalid_vars(bad_var: str) -> None:
    with pytest.raises(ValueError):
        render_prompt([PromptSection(name="s", order=0, template=f"X {{{{{bad_var}}}}}")], {"ok": "1"})


@given(n_turns=st.integers(min_value=3, max_value=10))
@settings(max_examples=25, deadline=None)
def test_prop_dsh_compaction_is_append_only_monotonic(n_turns: int) -> None:
    with tempfile.TemporaryDirectory() as td:
        logs = ContextLogStore(Path(td))
        for i in range(n_turns):
            logs.append("s", "turn/user", {"content": f"u{i} " + ("x" * 60)})
        before = len(logs.read_events("s"))
        svc = CompactionService(log_store=logs, model=_TinySummaryModel(), token_threshold=10, keep_tail=1)
        svc.compact_now("s")
        after = len(logs.read_events("s"))
        assert after >= before


@given(
    val=st.one_of(
        st.none(),
        st.text(max_size=40),
        st.integers(),
        st.dictionaries(st.text(min_size=1, max_size=10), st.text(max_size=20), max_size=4),
        st.lists(st.text(max_size=10), max_size=3),
    )
)
@settings(max_examples=40)
def test_prop_analytics_summary_to_str_always_str(val: object) -> None:
    out = _summary_to_str(val)
    assert isinstance(out, str)


@given(raw=st.text(min_size=1, max_size=60))
@settings(max_examples=35)
def test_prop_prompt_section_interpolate_false_never_fails_on_braces(raw: str) -> None:
    text = f'{{"json": "{{{{{raw}}}}}"}}'
    rendered = render_prompt([PromptSection(name="lit", order=0, template=text, interpolate=False)], {})
    assert isinstance(rendered.system_prompt, str)


@given(msg=st.text(min_size=1, max_size=60).filter(lambda s: bool(s.strip())))
@settings(max_examples=35, deadline=None)
def test_prop_copilot_auto_title_never_stuck_on_default(msg: str) -> None:
    title = _derive_session_title(msg)
    assert title
    assert len(title) <= 20
    assert "\n" not in title
    with tempfile.TemporaryDirectory() as td:
        logs = ContextLogStore(Path(td))
        comp = CompactionService(log_store=logs)
        asm = ContextAssembler(log_store=logs, compaction=comp)
        eng = CopilotEngine(assembler=asm, log_store=logs, compaction=comp, registry=CopilotToolRegistry())
        sid = eng.create_session("新对话")["session_id"]
        eng.send_message(sid, msg)
        sessions = eng.list_sessions()
        assert sessions and sessions[0]["title"] == title


@given(n_events=st.integers(min_value=1, max_value=5))
@settings(max_examples=20, deadline=None)
def test_prop_context_log_store_delete_idempotent(n_events: int) -> None:
    with tempfile.TemporaryDirectory() as td:
        logs = ContextLogStore(Path(td))
        for i in range(n_events):
            logs.append("chat_del", "turn/user", {"content": f"m{i}"})
        assert "chat_del" in logs.list_sessions()
        assert logs.delete_session("chat_del") is True
        assert "chat_del" not in logs.list_sessions()
        assert logs.read_events("chat_del") == []
        assert logs.delete_session("chat_del") is False


@given(tool_name=st.text(min_size=1, max_size=30))
@settings(max_examples=30)
def test_prop_copilot_registry_fail_closed_unknown_tool(tool_name: str) -> None:
    reg = CopilotToolRegistry()
    res = reg.execute(tool_name, {})
    assert res["ok"] is False


@given(seg=st.text(min_size=1, max_size=20).filter(lambda s: "/" not in s and "\\" not in s and s not in (".", "..")))
@settings(max_examples=25, deadline=None)
def test_prop_fs_path_guard_blocks_traversal(seg: str) -> None:
    with tempfile.TemporaryDirectory() as td:
        ws = Path(td) / "ws"
        ws.mkdir()
        with pytest.raises(ValueError):
            resolve_safe_path(ws, f"../{seg}")
        with pytest.raises(ValueError):
            resolve_safe_path(ws, ".env")


@given(n_turns=st.integers(min_value=6, max_value=14))
@settings(max_examples=20, deadline=None)
def test_prop_deterministic_compaction_strictly_reduces_large_history(n_turns: int) -> None:
    with tempfile.TemporaryDirectory() as td:
        logs = ContextLogStore(Path(td))
        for i in range(n_turns):
            logs.append("s_red", "turn/user", {"content": f"msg-{i} " + ("Z" * 300)})
        svc = CompactionService(log_store=logs, model=_TinySummaryModel(), token_threshold=50, keep_tail=2)
        res = svc.compact_now("s_red")
        assert res is not None
        assert res.saved_tokens_est > 0


@given(verb=st.sampled_from(["重启", "部署", "删除", "修改", "写入", "创建", "执行", "修复", "解决"]))
@settings(max_examples=20)
def test_prop_stop_guard_blocks_ungrounded_action_claims(verb: str) -> None:
    guarded, meta = guard_final_reply(f"已经为您{verb}完成了。", [])
    assert meta["grounded"] is False
    assert "未调用任何业务工具" in guarded
