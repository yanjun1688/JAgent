"""用户对话 session memory 的独立自检：存储语义与真实 PES 注入/隔离。"""

from __future__ import annotations

import threading
from concurrent.futures import ThreadPoolExecutor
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


def test_state_serializes_concurrent_session_shared_writeback_reads(tmp_path: Path) -> None:
    state = PesState(tmp_path / "concurrent.db")
    workers = 8
    barrier = threading.Barrier(workers)
    try:

        def worker(n: int) -> None:
            barrier.wait()
            for i in range(40):
                state.session_put("shared-session", {"k": f"{n}-{i}"})
                row = state.session_get("shared-session")
                assert set(row) == {"k"} and isinstance(row["k"], str)
                state.shared_put("ns", {"x": str(i)})
                assert isinstance(state.shared_get("ns").get("x"), str)
                state.commit("req-concurrent", "content_status", {"n": n, "i": i})
                assert "content_status" in state.read_back("req-concurrent")
                assert state.latest_for_target("content_status") is not None

        with ThreadPoolExecutor(max_workers=workers) as pool:
            futures = [pool.submit(worker, n) for n in range(workers)]
            for future in futures:
                future.result()  # 任一 sqlite 并发异常/断言失败都会在此抛出
    finally:
        state.close()


def test_conversation_memory_state_roundtrip_is_isolated_by_session(tmp_path: Path) -> None:
    state = PesState(tmp_path / "conversation.db")
    try:
        assert state.conversation_get("s1") is None
        state.conversation_put("s1", summary="摘要A", facts=["事实A"], through_seq=12)
        state.conversation_put("s2", summary="摘要B", facts=[], through_seq=4)
        state.conversation_put("s1", summary="摘要A2", facts=["事实B"], through_seq=20)
        assert state.conversation_get("s1") == {"summary": "摘要A2", "facts": ["事实B"], "through_seq": 20}
        assert state.conversation_get("s2") == {"summary": "摘要B", "facts": [], "through_seq": 4}
        # 对话压缩表与旧 session key-value 缓存互不混用。
        assert state.session_get("s1") == {}
    finally:
        state.close()
