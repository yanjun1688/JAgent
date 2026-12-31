"""DSH（DeepSeek Harness）上下文管理核心契约测试。"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from jagent.pes.context.assembler import ContextAssembler, assemble_context_for
from jagent.pes.context.compaction import CompactionService, project_derived_history
from jagent.pes.context.contributors import AgentInstructionsContributor, TimeContextContributor
from jagent.pes.context.log_store import ContextLogStore
from jagent.pes.context.models import PromptSection
from jagent.pes.context.registry import PromptRegistry, render_prompt
from jagent.pes.ports import ModelReply, NoModel


class _FakeSummaryModel:
    def complete(self, **kwargs: Any) -> ModelReply:
        return ModelReply(
            text="已将前序 4 轮对话压缩为结构化摘要：核心目标为完成 store 验真。", tokens_in=30, tokens_out=20
        )


def test_prompt_registry_order_bands_and_prefix_stability() -> None:
    reg = PromptRegistry()
    reg.register(PromptSection(name="policy:rules", order=100, template="Rule: {{rule}}"))
    reg.register(PromptSection(name="harness:identity", order=-1000, template="Identity: JAgent"))
    reg.register(PromptSection(name="role:sre", order=0, template="Role: SRE"))
    reg.register(PromptSection(name="empty:skip", order=50, template="   "))
    reg.register(PromptSection(name="dynamic:clock", order=1000, template="Now: {{now}}", is_dynamic=True))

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


def test_compaction_non_destructive_and_derived_history(tmp_path: Path) -> None:
    logs = ContextLogStore(tmp_path / "ctx")
    for i in range(6):
        logs.append("s_cmp", "turn/user", {"content": f"user message {i} " + ("x" * 80)})
        logs.append("s_cmp", "turn/assistant", {"content": f"assistant reply {i} " + ("y" * 80)})

    svc = CompactionService(log_store=logs, model=_FakeSummaryModel(), token_threshold=120, keep_tail=2)
    res = svc.compact_if_needed("s_cmp", trigger="pressure")
    assert res is not None
    assert res.saved_tokens_est > 0

    raw_events = logs.read_events("s_cmp")
    assert any(e.kind == "compaction/start" for e in raw_events)
    assert any(e.kind == "compaction/summary" for e in raw_events)
    assert sum(1 for e in raw_events if e.kind.startswith("turn/")) == 12

    derived = project_derived_history(raw_events)
    assert len(derived) == 3  # 1 summary anchor + 2 tail turns
    assert "结构化摘要" in derived[0]["content"]

    # 无模型时走确定性规则摘要兜底
    logs2 = ContextLogStore(tmp_path / "ctx2")
    for i in range(4):
        logs2.append("s_fallback", "turn/user", {"content": f"msg {i} " + ("z" * 100)})
    svc_no_model = CompactionService(log_store=logs2, model=NoModel(), token_threshold=50, keep_tail=1)
    res2 = svc_no_model.compact_now("s_fallback")
    assert res2 is not None
    assert "确定性摘要" in res2.summary_text


def test_assemble_context_for_waterfall_and_audit(tmp_path: Path) -> None:
    (tmp_path / "AGENTS.md").write_text("# Rule\nKeep deterministic.", encoding="utf-8")
    logs = ContextLogStore(tmp_path / "ctx")
    reg = PromptRegistry()
    reg.register(PromptSection(name="harness:identity", order=-1000, template="JAgent Core"))
    reg.register(PromptSection(name="role:api", order=0, template="API Tester for {{project}}"))

    assembler = ContextAssembler(
        log_store=logs,
        registry=reg,
        contributors=[AgentInstructionsContributor(workspace=tmp_path), TimeContextContributor()],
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

    events = logs.read_events("api_studio:proj_1")
    kinds = [e.kind for e in events]
    assert "request/header" in kinds
    assert "system/message" in kinds
    assert "request/context" in kinds
