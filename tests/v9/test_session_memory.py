"""用户对话 session memory 的独立自检：存储语义与真实 PES 注入/隔离。"""

from __future__ import annotations

from pathlib import Path

from jagent.pes.model import ScriptedModel
from jagent.pes.pipeline import RequestSpec
from jagent.pes.state import PesState
from jagent.pes.wiring import build_pes

PLAN_LIST = {
    "kind": "plan",
    "rationale": "列出工作区根目录",
    "tasks": [{"key": "t1", "capability": "fs_list", "args": {"path": "."}, "depends_on": []}],
}
SUMMARY_LIST = {
    "conclusion": "已列出工作区根目录。",
    "reasons": [{"text": "fs.list 返回了目录条目", "kind": "sourced", "ref": "step:t1"}],
}


def test_state_session_and_shared_memory_upsert_and_namespace_isolation(tmp_path: Path) -> None:
    state = PesState(tmp_path / "memory.db")
    try:
        assert state.session_get("s1") == {}
        state.session_put("s1", {"zeta": "1", "alpha": "2"})
        assert state.session_get("s1") == {"alpha": "2", "zeta": "1"}
        state.session_put("s1", {"alpha": "3"})  # 只覆盖给定键，其他键保留
        assert state.session_get("s1") == {"alpha": "3", "zeta": "1"}
        state.session_put("s2", {"alpha": "other"})
        assert state.session_get("s2") == {"alpha": "other"}
        assert state.session_get("s1") == {"alpha": "3", "zeta": "1"}
        state.session_put("s1", {})
        assert state.session_get("s1") == {"alpha": "3", "zeta": "1"}

        state.shared_put("ns1", {"k": "v"})
        state.shared_put("ns2", {"k": "v2"})
        assert state.shared_get("ns1") == {"k": "v"}
        assert state.shared_get("ns2") == {"k": "v2"}
        assert state.shared_get("missing") == {}
    finally:
        state.close()


def test_pipeline_reads_session_memory_into_planning_and_keeps_sessions_isolated(tmp_path: Path) -> None:
    model = ScriptedModel([PLAN_LIST, SUMMARY_LIST] * 3)
    app = build_pes(tmp_path, model=model, with_mcp=False)
    try:
        # s1 第一轮：无记忆可用；完成后写 last_conclusion。
        first = app.pipeline.handle(RequestSpec(text="第一轮", session_id="s1"))
        assert first.status == "completed"
        assert "会话记忆（可能有帮助）" not in model.calls[0][1]
        assert app.state.session_get("s1")["last_conclusion"] == "已列出工作区根目录。"
        first_request = first.request_id

        # s2 完全看不到 s1 的记忆。
        second = app.pipeline.handle(RequestSpec(text="另一会话", session_id="s2"))
        assert second.status == "completed"
        s2_prompt = model.calls[2][1]
        assert "会话记忆（可能有帮助）" not in s2_prompt
        assert "已列出工作区根目录。" not in s2_prompt

        # s1 第二轮真实通过 llm_plan 的 memory 围栏收到自己的记忆。
        third = app.pipeline.handle(RequestSpec(text="同会话下一轮", session_id="s1"))
        assert third.status == "completed"
        s1_next_prompt = model.calls[4][1]
        assert "## 会话记忆（可能有帮助）" in s1_next_prompt
        assert '<memory nonce="' in s1_next_prompt
        assert "last_conclusion: 已列出工作区根目录。" in s1_next_prompt
        assert f"last_request: {first_request}" in s1_next_prompt
        # 两轮后 last_conclusion 被覆盖为最新结论，last_request 指向第二次。
        memory = app.state.session_get("s1")
        assert memory["last_conclusion"] == "已列出工作区根目录。"
        assert memory["last_request"] == third.request_id
        assert memory["last_request"] != first_request
    finally:
        app.close()
