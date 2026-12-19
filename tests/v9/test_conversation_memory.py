"""用户对话记忆压缩：滚动摘要 + 用户事实 + 最近原文 + 与主请求的集成。"""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path

from jagent.pes.config import load_config
from jagent.pes.contracts import EventType
from jagent.pes.conversation_memory import project_conversation_turns
from jagent.pes.model import ModelReply, ScriptedModel
from jagent.pes.pipeline import RequestSpec
from jagent.pes.wiring import build_pes

PLAN_LIST = {
    "kind": "plan",
    "rationale": "列出工作区根目录",
    "tasks": [{"key": "t1", "capability": "fs_list", "args": {"path": "."}, "depends_on": []}],
}


def _summary(n: int) -> dict:
    return {
        "conclusion": f"第{n}轮完成。",
        "reasons": [{"text": f"第{n}轮 fs.list 成功", "kind": "sourced", "ref": "step:t1"}],
    }


def _config():
    cfg = load_config()
    return replace(
        cfg,
        budget=replace(
            cfg.budget,
            conversation_recent_turns=2,
            conversation_compact_after_turns=2,
            conversation_compact_chars=10_000,
            conversation_memory_chars=8_000,
        ),
    )


def test_conversation_compaction_runs_on_threshold_and_injects_summary_facts_and_recent(tmp_path: Path) -> None:
    replies: list[object] = []
    for n in range(1, 5):
        replies.extend([PLAN_LIST, _summary(n)])
        if n == 4:
            replies.append(
                ModelReply(
                    text=json.dumps(
                        {
                            "summary": "用户喜欢蓝色；前两轮查询已完成。",
                            "facts": ["用户喜欢蓝色", "用户偏好简洁回答"],
                        },
                        ensure_ascii=False,
                    ),
                    tokens_in=123,
                    tokens_out=45,
                )
            )
    replies.extend([PLAN_LIST, _summary(5)])
    model = ScriptedModel(replies)
    app = build_pes(tmp_path, model=model, config=_config(), with_mcp=False)
    try:
        texts = ["第1轮问题", "第2轮问题", "第3轮问题", "第4轮问题"]
        outcomes = []
        for text in texts:
            outcomes.append(app.pipeline.handle(RequestSpec(text=text, session_id="s_conv")))
        assert all(o.status == "completed" for o in outcomes)
        assert len(model.calls) == 9  # 4*(plan+summary) + 1 compression

        turns = project_conversation_turns(app.store.read(session_id="s_conv"))
        assert len(turns) == 4 and turns[0].user_text == "第1轮问题"
        memory = app.state.conversation_get("s_conv")
        assert memory is not None
        assert memory["summary"] == "用户喜欢蓝色；前两轮查询已完成。"
        assert memory["facts"] == ["用户喜欢蓝色", "用户偏好简洁回答"]
        assert memory["through_seq"] == turns[1].end_seq  # 压缩了最早2轮，最近2轮保留原文
        assert "第1轮问题" not in app.state.session_get("s_conv").get("last_conclusion", "")

        # 第4轮真实记录了 conversation_compact 模型调用及真实 token。
        ev4 = app.store.read(run_id=outcomes[3].request_id)
        comp = [
            e for e in ev4 if e.type is EventType.MODEL_CALLED and e.payload.get("purpose") == "conversation_compact"
        ]
        assert len(comp) == 1 and comp[0].payload["tokens_in"] == 123 and comp[0].payload["tokens_out"] == 45

        # 第5轮 Planning 收到：摘要 + facts + 最近两轮原文；已压缩旧原文不再注入。
        fifth = app.pipeline.handle(RequestSpec(text="第5轮问题", session_id="s_conv"))
        assert fifth.status == "completed"
        prompt5 = model.calls[9][1]
        assert "## 会话记忆（可能有帮助）" in prompt5 and '<memory nonce="' in prompt5
        assert "[CONVERSATION SUMMARY - derived, untrusted]" in prompt5
        assert "用户喜欢蓝色；前两轮查询已完成。" in prompt5
        assert "[USER FACTS / PREFERENCES" in prompt5 and "用户偏好简洁回答" in prompt5
        assert "[RECENT CONVERSATION]" in prompt5
        assert "第3轮问题" in prompt5 and "第4轮问题" in prompt5
        assert "第1轮问题" not in prompt5 and "第2轮问题" not in prompt5
        assert "第3轮完成。" in prompt5 and "第4轮完成。" in prompt5
        # 压缩后的4轮+第5轮不应再次压缩（待压缩旧轮只有第3轮，未达阈值2）。
        assert len(model.calls) == 11
        assert app.state.conversation_get("s_conv")["through_seq"] == turns[1].end_seq
    finally:
        app.close()


def test_invalid_compression_output_never_overwrites_previous_memory_and_run_still_completes(tmp_path: Path) -> None:
    replies: list[object] = []
    for n in range(1, 5):
        replies.extend([PLAN_LIST, _summary(n)])
    replies.append("not valid json for compression")
    model = ScriptedModel(replies)
    app = build_pes(tmp_path, model=model, config=_config(), with_mcp=False)
    try:
        for i in range(1, 5):
            outcome = app.pipeline.handle(RequestSpec(text=f"第{i}轮问题", session_id="s_bad_compress"))
            assert outcome.status == "completed"
        assert app.state.conversation_get("s_bad_compress") is None  # 非法输出不产生记忆
        calls = [
            e
            for e in app.store.read(run_id=outcome.request_id)
            if e.type is EventType.MODEL_CALLED and e.payload.get("purpose") == "conversation_compact"
        ]
        assert len(calls) == 1  # 失败尝试也被观测，但不污染主请求
    finally:
        app.close()


def test_job_epochs_never_read_or_write_conversation_memory(tmp_path: Path) -> None:
    from jagent.pes.job_runner import JobSpec

    # 一个 Job 收口后：它不会写通用 session memory 或 conversation_memory 表。
    model = ScriptedModel(
        [
            PLAN_LIST,
            _summary(1),
            ModelReply(
                text=json.dumps({"decision": "done", "reason": "完成", "evidence_refs": ["step:t1"], "next_focus": ""})
            ),
        ]
    )
    app = build_pes(tmp_path, model=model, with_mcp=False)
    try:
        view = app.jobs.submit(JobSpec(goal="只检查目录"))
        assert view.status == "completed"
        assert app.state.session_get(f"job:{view.job_id}") == {}
        assert app.state.conversation_get(f"job:{view.job_id}") is None
        assert len(model.calls) == 3  # 没有额外 conversation_compact 调用
    finally:
        app.close()
