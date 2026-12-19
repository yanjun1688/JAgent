"""P1-A：Summary 的作用域契约。Job Epoch 只产出局部增量，不允许冒充累计进度。"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from jagent.pes.contracts import EventType
from jagent.pes.job_runner import JobSpec
from jagent.pes.model import ScriptedModel
from jagent.pes.pipeline import RequestSpec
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


def _job_done() -> str:
    return json.dumps(
        {"decision": "done", "reason": "完成", "evidence_refs": ["step:t1"], "next_focus": ""},
        ensure_ascii=False,
    )


def test_request_summary_scope_is_explicit_and_invalid_scope_fails_closed(tmp_path: Path) -> None:
    model = ScriptedModel([PLAN_LIST, SUMMARY_LIST])
    app = build_pes(tmp_path, model=model, with_mcp=False)
    try:
        outcome = app.pipeline.handle(RequestSpec(text="列出目录", session_id="s_scope_default"))
        assert outcome.status == "completed"
        events = app.store.read(run_id=outcome.request_id)
        context = next(e for e in events if e.type is EventType.CONTEXT_CREATED)
        rendered = next(e for e in events if e.type is EventType.SUMMARY_RENDERED)
        assert "summary_scope" not in context.payload  # 默认值不膨胀旧事件
        assert rendered.payload["scope"] == "request"
        assert "本轮执行范围" not in model.calls[1][0]

        before = len(app.store.read())
        with pytest.raises(ValueError, match="summary_scope"):
            app.pipeline.handle(RequestSpec(text="非法作用域", session_id="s_scope_bad", summary_scope="global"))
        assert len(app.store.read()) == before
    finally:
        app.close()


def test_job_epoch_summary_scope_is_epoch_delta_and_only_describes_local_facts(tmp_path: Path) -> None:
    model = ScriptedModel([PLAN_LIST, SUMMARY_LIST, _job_done()])
    app = build_pes(tmp_path, model=model, with_mcp=False)
    try:
        view = app.jobs.submit(JobSpec(goal="一轮目录巡检"))
        assert view.status == "completed"
        run_events = app.store.read(run_id=view.epochs[0].epoch_run_id)
        context = next(e for e in run_events if e.type is EventType.CONTEXT_CREATED)
        rendered = next(e for e in run_events if e.type is EventType.SUMMARY_RENDERED)
        assert context.payload["summary_scope"] == "epoch_delta"
        assert rendered.payload["scope"] == "epoch_delta"
        assert view.checkpoints[0]["summary"]["scope"] == "epoch_delta"

        # Summarize 模型被明确告知只报告本轮，不得对未出现的全局状态作缺席断言。
        summarize_system = model.calls[1][0]
        assert "本轮执行范围" in summarize_system
        assert "不得对未在本轮事实中出现的" in summarize_system

        # Decider 的权威顺序：累计证据高于局部 Summary。
        decider_system = model.calls[2][0]
        assert "局部摘要" in decider_system
        assert "不能作为累计进度或完成依据" in decider_system
        assert "当前 Epoch" in decider_system
    finally:
        app.close()
