"""JAgent 上下文管理契约测试（借鉴 DSH 的事件投影 / user 快照 / 压缩思想）。"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from jagent.pes.context.assembler import ContextAssembler, assemble_context_for
from jagent.pes.context.compaction import CompactionService, project_derived_history
from jagent.pes.context.contributors import (
    AgentInstructionsContributor,
    TimeContextContributor,
    WorkingDirectoryContributor,
)
from jagent.pes.context.log_store import ContextLogStore
from jagent.pes.context.models import PromptSection, estimate_messages_tokens, estimate_tokens
from jagent.pes.context.registry import PromptRegistry, render_prompt
from jagent.pes.ports import ModelReply, NoModel


class _FakeSummaryModel:
    def complete(self, **kwargs: Any) -> ModelReply:
        return ModelReply(
            text="已将前序 4 轮对话压缩为结构化摘要：核心目标为完成 store 验真。", tokens_in=30, tokens_out=20
        )


class _LongSummaryModel:
    def complete(self, **kwargs: Any) -> ModelReply:
        return ModelReply(text="Z" * 20_000)


def test_prompt_registry_order_bands_and_prefix_stability() -> None:
    reg = PromptRegistry()
    reg.register(PromptSection(name="policy:rules", order=100, template="Rule: {{rule}}"))
    reg.register(PromptSection(name="harness:identity", order=-1000, template="Identity: JAgent"))
    reg.register(PromptSection(name="role:sre", order=0, template="Role: SRE"))
    reg.register(PromptSection(name="empty:skip", order=50, template="   "))
    reg.register(PromptSection(name="dyn:tail", order=1000, template="Now: {{now}}", is_dynamic=True))

    out1 = render_prompt(reg.sections(), {"rule": "Fail-Closed", "now": "2026-12-31T14:00:00Z"})
    out2 = render_prompt(reg.sections(), {"rule": "Fail-Closed", "now": "2026-12-31T14:05:00Z"})

    assert out1.system_prompt.index("Identity: JAgent") < out1.system_prompt.index("Role: SRE")
    assert out1.system_prompt.index("Role: SRE") < out1.system_prompt.index("Rule: Fail-Closed")
    assert out1.system_prompt.index("Rule: Fail-Closed") < out1.system_prompt.index("Now: 2026-12-31T14:00:00Z")
    assert "empty:skip" not in [b.name for b in out1.breakdown]
    assert out1.prefix_hash == out2.prefix_hash
    assert out1.system_prompt != out2.system_prompt


def test_render_prompt_strict_variables_fail_closed() -> None:
    sec = [PromptSection(name="s1", order=0, template="Hello {{missing_var}}")]
    with pytest.raises(ValueError, match="missing_var"):
        render_prompt(sec, {})

    bad_tag = [PromptSection(name="s2", order=0, template="Broken {{unclosed")]
    with pytest.raises(ValueError, match="闭合"):
        render_prompt(bad_tag, {})

    for forbidden in ("__class__", "constructor", "prototype", "__proto__"):
        proto_sec = [PromptSection(name="s3", order=0, template=f"Bad {{{{{forbidden}}}}}")]
        with pytest.raises(ValueError, match="保留名"):
            render_prompt(proto_sec, {forbidden: "x"})


def test_agent_instructions_contributor_byte_budget(tmp_path: Path) -> None:
    (tmp_path / "AGENTS.md").write_text("A" * 500, encoding="utf-8")
    contrib = AgentInstructionsContributor(workspace=tmp_path, byte_budget=120)
    sections = contrib.contribute(session_id="s1", variables={})
    assert len(sections) == 1
    assert len(sections[0].template.encode("utf-8")) <= 160
    assert "truncated" in sections[0].template


def test_log_store_append_only_and_write_through_reload(tmp_path: Path) -> None:
    store1 = ContextLogStore(tmp_path / "ctx")
    store1.append("sess_1", "request/header", {"model": "deepseek"})
    store1.append("sess_1", "turn/user", {"content": "hello"})
    store1.append("sess_1", "turn/assistant", {"content": "world"})

    store2 = ContextLogStore(tmp_path / "ctx")
    assert [e.to_dict() for e in store1.read_events("sess_1")] == [e.to_dict() for e in store2.read_events("sess_1")]
    assert "sess_1" in store2.list_sessions()


def test_compaction_non_destructive_user_checkpoint_and_end_marker(tmp_path: Path) -> None:
    logs = ContextLogStore(tmp_path / "ctx")
    for i in range(6):
        logs.append("s_cmp", "turn/user", {"content": f"user message {i} " + ("x" * 80)})
        logs.append("s_cmp", "turn/assistant", {"content": f"assistant reply {i} " + ("y" * 80)})

    svc = CompactionService(log_store=logs, model=_FakeSummaryModel(), token_threshold=120, keep_tail=2)
    res = svc.compact_if_needed("s_cmp", trigger="pressure")
    assert res is not None
    assert res.saved_tokens_est > 0
    assert res.compacted_events == 10

    raw_events = logs.read_events("s_cmp")
    assert any(e.kind == "compaction/start" for e in raw_events)
    assert any(e.kind == "compaction/summary" for e in raw_events)
    assert any(e.kind == "compaction/end" for e in raw_events)
    assert sum(1 for e in raw_events if e.kind.startswith("turn/")) == 12

    derived = project_derived_history(raw_events)
    assert len(derived) == 3  # 1 user checkpoint + 2 tail turns
    assert derived[0]["role"] == "user"  # never elevate a summary to system
    assert "<compacted-summary>" in derived[0]["content"]
    assert "结构化摘要" in derived[0]["content"]
    assert all(m["role"] != "system" for m in derived)
    assert derived[-1]["role"] == "assistant"


def test_compaction_requires_shrink_and_never_destroys_history_without_model(tmp_path: Path) -> None:
    logs = ContextLogStore(tmp_path / "ctx")
    for i in range(4):
        logs.append("s_no_model", "turn/user", {"content": f"msg {i} " + ("z" * 100)})
    original = project_derived_history(logs.read_events("s_no_model"))
    svc_no_model = CompactionService(log_store=logs, model=NoModel(), token_threshold=50, keep_tail=1)
    assert svc_no_model.compact_now("s_no_model") is None
    assert not any(e.kind.startswith("compaction/") for e in logs.read_events("s_no_model"))
    assert project_derived_history(logs.read_events("s_no_model")) == original

    logs_grow = ContextLogStore(tmp_path / "ctx_grow")
    for i in range(4):
        logs_grow.append("s_grow", "turn/user", {"content": f"msg {i} " + ("x" * 80)})
    before = project_derived_history(logs_grow.read_events("s_grow"))
    svc_grow = CompactionService(log_store=logs_grow, model=_LongSummaryModel(), token_threshold=50, keep_tail=1)
    assert svc_grow.compact_now("s_grow") is None
    assert not any(e.kind.startswith("compaction/") for e in logs_grow.read_events("s_grow"))
    assert project_derived_history(logs_grow.read_events("s_grow")) == before


def test_runtime_context_is_user_snapshot_not_system_prompt(tmp_path: Path) -> None:
    now = [datetime(2026, 12, 31, 14, 0, 0, tzinfo=UTC)]
    logs = ContextLogStore(tmp_path / "ctx")
    reg = PromptRegistry([PromptSection(name="static", order=0, template="Stable system")])
    assembler = ContextAssembler(
        log_store=logs,
        registry=reg,
        runtime_contributors=[
            WorkingDirectoryContributor(tmp_path),
            TimeContextContributor(refresh_interval_s=600, clock=lambda: now[0]),
        ],
        compaction=CompactionService(log_store=logs, model=NoModel()),
    )

    first = assemble_context_for(assembler, session_id="s_rt", purpose="p")
    assert first.system_prompt == "Stable system"
    assert "Current UTC time" not in first.system_prompt
    assert "Current working directory" not in first.system_prompt
    assert len(first.derived_messages) == 1
    snapshot = first.derived_messages[0]
    assert snapshot["role"] == "user"
    assert snapshot["content"].startswith("<system-reminder>")
    assert "Current UTC time: 2026-12-31T14:00:00Z" in snapshot["content"]
    assert "Current working directory:" in snapshot["content"]
    runtime_events = [e for e in logs.read_events("s_rt") if e.kind == "context/runtime"]
    assert len(runtime_events) == 1

    # Same facts within the throttle window: no new snapshot, no system change.
    now[0] += timedelta(seconds=300)
    second = assemble_context_for(assembler, session_id="s_rt", purpose="p")
    assert second.system_prompt == first.system_prompt
    assert len(second.derived_messages) == 1
    assert len([e for e in logs.read_events("s_rt") if e.kind == "context/runtime"]) == 1

    # Past the refresh interval: append another user snapshot; system stays stable.
    now[0] += timedelta(seconds=301)
    third = assemble_context_for(assembler, session_id="s_rt", purpose="p")
    assert third.system_prompt == "Stable system"
    assert [m["role"] for m in third.derived_messages] == ["user", "user"]
    assert "Current UTC time: 2026-12-31T14:10:01Z" in third.derived_messages[-1]["content"]
    assert third.prefix_hash == first.prefix_hash


def test_full_request_budget_drives_compaction_and_display_uses_same_total(tmp_path: Path) -> None:
    logs = ContextLogStore(tmp_path / "ctx")
    logs.append("s_budget", "turn/user", {"content": "a" * 120})
    logs.append("s_budget", "turn/assistant", {"content": "b" * 120})
    reg = PromptRegistry([PromptSection(name="big", order=0, template="X" * 600)])
    compaction = CompactionService(
        log_store=logs,
        model=_FakeSummaryModel(),
        token_threshold=150,
        keep_tail=1,
    )
    assembler = ContextAssembler(log_store=logs, registry=reg, compaction=compaction)
    assembled = assemble_context_for(assembler, session_id="s_budget", purpose="p")

    # The message content alone is far below 150; the complete request crosses it
    # only because the system prompt is included in the same budget.
    assert estimate_messages_tokens(assembled.derived_messages) < 150
    assert assembled.total_tokens_est > 150
    assert assembled.budget_limit_tokens == 150
    assert assembled.compacted_count == 1
    assert any(e.kind == "compaction/summary" for e in logs.read_events("s_budget"))
    assert assembled.total_tokens_est == (
        estimate_tokens(assembled.system_prompt) + estimate_messages_tokens(assembled.derived_messages)
    )
    inspected = assembler.inspect_session("s_budget")
    assert inspected["total_tokens_est"] == assembled.total_tokens_est
    assert inspected["budget_limit_tokens"] == 150


def test_context_window_ratio_threshold_is_configurable(tmp_path: Path) -> None:
    logs = ContextLogStore(tmp_path / "ctx")
    svc = CompactionService(
        log_store=logs,
        model=NoModel(),
        context_window_tokens=1000,
        output_reserve_tokens=100,
        threshold_ratio=0.8,
        keep_tail=1,
    )
    assert svc.token_threshold == 700
    assert svc.compact_if_needed("s", trigger="pressure", current_tokens=699) is None


def test_derived_history_contains_tool_calls_and_results(tmp_path: Path) -> None:
    logs = ContextLogStore(tmp_path / "ctx")
    logs.append("s_tools", "turn/user", {"content": "check things"})
    logs.append(
        "s_tools",
        "turn/assistant_tool_calls",
        {"content": "", "tool_calls": [{"id": "c1", "name": "echo", "arguments": '{"x": 1}'}]},
    )
    logs.append(
        "s_tools",
        "copilot/tool_result",
        {
            "call_id": "c1",
            "tool": "echo",
            "args": {"x": 1},
            "result": {"ok": True, "data": {"answer": 42}},
            "observation": '{"ok": true, "data": {"answer": 42}}',
        },
    )
    logs.append("s_tools", "turn/assistant", {"content": "answer is 42"})

    derived = project_derived_history(logs.read_events("s_tools"))
    assert [m["role"] for m in derived] == ["user", "assistant", "tool", "assistant"]
    call = derived[1]["tool_calls"][0]
    assert call["id"] == "c1"
    assert call["type"] == "function"
    assert call["function"] == {"name": "echo", "arguments": '{"x": 1}'}
    assert derived[2] == {"role": "tool", "tool_call_id": "c1", "content": '{"ok": true, "data": {"answer": 42}}'}
    assert estimate_messages_tokens(derived) > sum(estimate_tokens(m["content"]) for m in derived)


def test_compaction_keeps_tool_call_result_pairs_balanced(tmp_path: Path) -> None:
    logs = ContextLogStore(tmp_path / "ctx")
    logs.append("s_pair", "turn/user", {"content": "u0 " + "a" * 200})
    logs.append(
        "s_pair",
        "turn/assistant_tool_calls",
        {"content": "", "tool_calls": [{"id": "c1", "name": "echo", "arguments": "{}"}]},
    )
    logs.append(
        "s_pair",
        "copilot/tool_result",
        {"call_id": "c1", "tool": "echo", "result": {"ok": True}, "observation": "obs " + "o" * 500},
    )
    logs.append("s_pair", "turn/assistant", {"content": "final " + "f" * 200})
    svc = CompactionService(log_store=logs, model=_FakeSummaryModel(), token_threshold=50, keep_tail=1)
    result = svc.compact_now("s_pair")
    assert result is not None
    derived = project_derived_history(logs.read_events("s_pair"))
    assert derived[0]["role"] == "user" and "<compacted-summary>" in derived[0]["content"]
    assert derived[-1]["role"] == "assistant"
    assert not any(m["role"] == "tool" for m in derived)  # whole pair was summarized together


def test_second_compaction_absorbs_previous_checkpoint_in_place(tmp_path: Path) -> None:
    logs = ContextLogStore(tmp_path / "ctx")
    for i in range(8):
        logs.append("s_repeat", "turn/user", {"content": f"u{i} " + ("x" * 100)})
        logs.append("s_repeat", "turn/assistant", {"content": f"a{i} " + ("y" * 100)})
    svc = CompactionService(log_store=logs, model=_FakeSummaryModel(), token_threshold=50, keep_tail=2)
    first = svc.compact_if_needed("s_repeat", trigger="pressure", current_tokens=1000)
    assert first is not None

    for i in range(8, 10):
        logs.append("s_repeat", "turn/user", {"content": f"u{i} " + ("x" * 100)})
        logs.append("s_repeat", "turn/assistant", {"content": f"a{i} " + ("y" * 100)})
    second = svc.compact_if_needed("s_repeat", trigger="pressure", current_tokens=1000)
    assert second is not None
    assert second.covered_start_seq == 1  # inherited the old checkpoint's original start

    derived = project_derived_history(logs.read_events("s_repeat"))
    assert [m["role"] for m in derived] == ["user", "user", "assistant"]
    assert "<compacted-summary>" in derived[0]["content"]
    assert derived[1]["content"].startswith("u9 ")
    assert derived[2]["content"].startswith("a9 ")
    # The old summary must not remain as a duplicate/stale message after absorption.
    assert sum("<compacted-summary>" in str(m["content"]) for m in derived) == 1
    assert sum(1 for e in logs.read_events("s_repeat") if e.kind == "compaction/end") == 2


def test_assemble_context_for_waterfall_and_audit(tmp_path: Path) -> None:
    (tmp_path / "AGENTS.md").write_text("# Rule\nKeep deterministic.", encoding="utf-8")
    logs = ContextLogStore(tmp_path / "ctx")
    reg = PromptRegistry()
    reg.register(PromptSection(name="harness:identity", order=-1000, template="JAgent Core"))
    reg.register(PromptSection(name="role:api", order=0, template="API Tester for {{project}}"))

    assembler = ContextAssembler(
        log_store=logs,
        registry=reg,
        contributors=[AgentInstructionsContributor(workspace=tmp_path)],
        runtime_contributors=[WorkingDirectoryContributor(tmp_path), TimeContextContributor()],
        compaction=CompactionService(log_store=logs, model=NoModel()),
    )
    assembled = assemble_context_for(
        assembler,
        session_id="api_studio:proj_1",
        purpose="generate_cases",
        variables={"project": "store"},
    )
    assert "JAgent Core" in assembled.system_prompt
    assert "API Tester for store" in assembled.system_prompt
    assert "Keep deterministic." in assembled.system_prompt
    assert "Current UTC time" not in assembled.system_prompt
    assert any(m["role"] == "user" and "<system-reminder>" in m["content"] for m in assembled.derived_messages)

    events = logs.read_events("api_studio:proj_1")
    kinds = [e.kind for e in events]
    assert "request/header" in kinds
    assert "system/message" in kinds
    assert "request/context" in kinds
    assert "context/runtime" in kinds
