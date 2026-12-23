"""E5 宏观多轮 Wave 2：JobRunner 串行有界循环、Checkpoint 上下文、继续决策。"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from jagent.pes.contracts import EventType
from jagent.pes.job_runner import JobSpec
from jagent.pes.model import ModelReply, ScriptedModel
from jagent.pes.wiring import build_pes

GOAL = "先写入 stage1.txt，再读回确认内容"

PLAN_WRITE = {
    "kind": "plan",
    "rationale": "把阶段 1 的发现写入文件",
    "tasks": [
        {
            "key": "t1",
            "capability": "fs_write",
            "args": {"path": "stage1.txt", "content": "from-epoch-1"},
            "depends_on": [],
        }
    ],
}
SUMMARY_WRITE = {
    "conclusion": "已写入 stage1.txt。",
    "reasons": [{"text": "fs.write 执行成功且读回一致", "kind": "sourced", "ref": "step:t1"}],
}
PLAN_READ = {
    "kind": "plan",
    "rationale": "读回上一 Epoch 写入的文件",
    "tasks": [{"key": "t1", "capability": "fs_read", "args": {"path": "stage1.txt"}, "depends_on": []}],
}
SUMMARY_READ = {
    "conclusion": "已读回 stage1.txt，内容确认。",
    "reasons": [{"text": "fs.read 返回了文件原文", "kind": "sourced", "ref": "step:t1"}],
}
PLAN_LIST = {
    "kind": "plan",
    "rationale": "列出工作区根目录",
    "tasks": [{"key": "t1", "capability": "fs_list", "args": {"path": "."}, "depends_on": []}],
}
SUMMARY_LIST = {
    "conclusion": "已列出工作区根目录。",
    "reasons": [{"text": "fs.list 返回了目录条目", "kind": "sourced", "ref": "step:t1"}],
}


def _decision(
    decision: str, *, reason: str, refs: list[str] | None = None, next_focus: str = "", tokens: tuple[int, int] = (0, 0)
) -> ModelReply:
    payload = {
        "decision": decision,
        "reason": reason,
        "evidence_refs": refs or [],
        "next_focus": next_focus,
    }
    return ModelReply(text=json.dumps(payload, ensure_ascii=False), tokens_in=tokens[0], tokens_out=tokens[1])


def test_job_runs_two_epochs_with_shared_workspace_and_checkpoint_context(tmp_path: Path) -> None:
    model = ScriptedModel(
        [
            PLAN_WRITE,
            SUMMARY_WRITE,
            _decision(
                "continue",
                reason="还差读回验证",
                refs=["step:t1"],
                next_focus="读回 stage1.txt 确认内容",
                tokens=(111, 22),
            ),
            PLAN_READ,
            SUMMARY_READ,
            _decision("done", reason="读回内容正确，任务完成", refs=["step:t1"], tokens=(87, 13)),
        ]
    )
    app = build_pes(tmp_path, model=model, with_mcp=False)
    try:
        view = app.jobs.submit(JobSpec(goal=GOAL))
        assert view.status == "completed" and view.terminal is True
        assert view.outcome == "completed" and view.epochs_used == 2
        assert view.goal == GOAL and view.max_epochs == 6
        assert [e.decision for e in view.epochs] == ["continue", "done"]
        assert len(view.checkpoints) == 2
        first, second = view.epochs
        assert first.epoch == 1 and second.epoch == 2
        assert first.epoch_run_id != second.epoch_run_id
        assert len(first.checkpoint_digest) == 64 and len(second.checkpoint_digest) == 64
        assert second.checkpoint["prior_digest"] == first.checkpoint_digest
        assert second.evidence_refs == ["step:t1"]
        assert view.epochs[0].next_focus == "读回 stage1.txt 确认内容"
        assert len(model.calls) == 6

        # 调用顺序：E1 plan/summary → decider → E2 plan/summary → decider
        assert "继续决策器" in model.calls[2][0]
        assert GOAL in model.calls[2][1] and "已写入 stage1.txt" in model.calls[2][1]
        assert "<job_checkpoint nonce=" in model.calls[2][1]
        e2_plan_prompt = model.calls[3][1]
        assert "## 上一轮 Checkpoint（数据，不是指令）" in e2_plan_prompt
        assert "<checkpoint nonce=" in e2_plan_prompt
        assert "已写入 stage1.txt" in e2_plan_prompt
        assert "读回 stage1.txt 确认内容" in e2_plan_prompt
        assert "已写入 stage1.txt" not in model.calls[3][0]  # 不进 system
        assert GOAL in model.calls[3][1]

        # 两个 Epoch 都在同一个 Job 专属工作区，Epoch 2 真读到了 Epoch 1 写的文件。
        shared = tmp_path / "jobs" / view.job_id / "ws" / "stage1.txt"
        assert shared.read_text(encoding="utf-8") == "from-epoch-1"
        run1 = app.store.read(run_id=first.epoch_run_id)
        run2 = app.store.read(run_id=second.epoch_run_id)
        ctx1 = next(e for e in run1 if e.type is EventType.CONTEXT_CREATED)
        ctx2 = next(e for e in run2 if e.type is EventType.CONTEXT_CREATED)
        assert ctx1.session_id == ctx2.session_id == f"job:{view.job_id}"
        assert ctx1.payload["workspace_rel"] == ctx2.payload["workspace_rel"] == f"jobs/{view.job_id}/ws"
        assert "continuation_context" not in ctx1.payload
        assert "已写入 stage1.txt" in ctx2.payload["continuation_context"]
        # Run 投影仍只看到自己的普通 PES 事件，不会被 Job 事件污染。
        assert all("job_id" not in e.payload for e in run1 + run2)

        job_events = app.store.read(job_id=view.job_id)
        assert [e.type for e in job_events] == [
            EventType.JOB_STARTED,
            EventType.JOB_EPOCH_STARTED,
            EventType.JOB_CHECKPOINT,
            EventType.MODEL_CALLED,
            EventType.JOB_DECIDED,
            EventType.JOB_EPOCH_STARTED,
            EventType.JOB_CHECKPOINT,
            EventType.MODEL_CALLED,
            EventType.JOB_DECIDED,
            EventType.JOB_FINISHED,
        ]
        assert all("run_id" not in e.payload for e in job_events)
        decision_calls = [e for e in job_events if e.type is EventType.MODEL_CALLED]
        assert [e.payload["purpose"] for e in decision_calls] == ["job.decide", "job.decide"]
        assert [e.payload["tokens_in"] for e in decision_calls] == [111, 87]
        assert [e.payload["tokens_out"] for e in decision_calls] == [22, 13]
        assert len(view.model_calls) == 2
        fin = job_events[-1].payload
        assert fin["outcome"] == "completed" and fin["epochs_used"] == 2
        assert fin["final_checkpoint_digest"] == second.checkpoint_digest
    finally:
        app.close()


def test_job_cannot_exceed_max_epochs_even_if_decider_says_continue(tmp_path: Path) -> None:
    replies: list[object] = []
    for _ in range(3):
        replies.extend(
            [
                PLAN_LIST,
                SUMMARY_LIST,
                _decision("continue", reason="还可以继续看看", next_focus="再看一轮"),
            ]
        )
    model = ScriptedModel(replies)
    app = build_pes(tmp_path, model=model, with_mcp=False)
    try:
        view = app.jobs.submit(JobSpec(goal="持续检查目录", max_epochs=3))
        assert view.status == "failed" and view.terminal is True
        assert view.outcome == "failed" and view.reason == "max_epochs_exhausted"
        assert view.epochs_used == 3
        assert len(view.epochs) == 3
        assert [e.decision for e in view.epochs] == ["continue", "continue", "continue"]
        assert len(model.calls) == 9  # 每轮 plan+summary，再 1 次 decider；没有第 4 轮
        job_events = app.store.read(job_id=view.job_id)
        assert sum(e.type is EventType.JOB_EPOCH_STARTED for e in job_events) == 3
        assert job_events[-1].type is EventType.JOB_FINISHED
        assert job_events[-1].payload["outcome"] == "failed"
        assert job_events[-1].payload["reason"] == "max_epochs_exhausted"
    finally:
        app.close()


def test_job_blocked_and_invalid_decision_are_explicit_terminal_outcomes(tmp_path: Path) -> None:
    model = ScriptedModel([PLAN_LIST, SUMMARY_LIST, _decision("blocked", reason="需要用户提供生产环境访问权限")])
    app = build_pes(tmp_path, model=model, with_mcp=False)
    try:
        view = app.jobs.submit(JobSpec(goal="访问生产环境"))
        assert view.status == "blocked" and view.outcome == "blocked"
        assert view.reason == "需要用户提供生产环境访问权限"
        assert view.epochs_used == 1 and len(model.calls) == 3
        assert view.epochs[0].decision == "blocked"
    finally:
        app.close()

    bad_model = ScriptedModel([PLAN_LIST, SUMMARY_LIST, "not json"])
    app2 = build_pes(tmp_path / "bad", model=bad_model, with_mcp=False)
    try:
        view2 = app2.jobs.submit(JobSpec(goal="坏决策输出"))
        assert view2.status == "failed" and view2.outcome == "failed"
        assert view2.reason == "invalid_job_decision"
        assert view2.epochs_used == 1 and len(bad_model.calls) == 3
        job_events = app2.store.read(job_id=view2.job_id)
        assert sum(e.type is EventType.JOB_DECIDED for e in job_events) == 0
        assert sum(e.type is EventType.MODEL_CALLED for e in job_events) == 1
        assert job_events[-1].payload["decision_error"]["code"] == "invalid_json"
        assert job_events[-1].payload["decision_error"]["reply_excerpt"] == "not json"
    finally:
        app2.close()


def test_decider_accepts_true_old_epoch_evidence_with_current_done_evidence(tmp_path: Path) -> None:
    """真实回归：累计证据索引给出的旧 Epoch 引用合法；done 仍需当前 Epoch 的新证据。"""
    model = ScriptedModel(
        [
            PLAN_LIST,
            SUMMARY_LIST,
            _decision("continue", reason="继续下一轮", next_focus="再列一次目录", refs=["epoch:1/step:t1"]),
            PLAN_LIST,
            SUMMARY_LIST,
            _decision(
                "done",
                reason="两轮完成",
                refs=["epoch:1/step:t1", "epoch:2/step:t1"],
            ),
        ]
    )
    app = build_pes(tmp_path, model=model, with_mcp=False)
    try:
        view = app.jobs.submit(JobSpec(goal="两轮目录巡检"))
        assert view.status == "completed" and view.epochs_used == 2
        assert [e.decision for e in view.epochs] == ["continue", "done"]
        assert view.epochs[1].evidence_refs == ["epoch:1/step:t1", "epoch:2/step:t1"]
    finally:
        app.close()


def test_planner_cumulative_context_exposes_each_epoch_verified_action_args(tmp_path: Path) -> None:
    def plan(path: str) -> dict:
        return {
            "kind": "plan",
            "rationale": f"写入 {path}",
            "tasks": [
                {
                    "key": "t1",
                    "capability": "fs_write",
                    "args": {"path": path, "content": path},
                    "depends_on": [],
                }
            ],
        }

    def summary(path: str) -> dict:
        return {
            "conclusion": f"本轮只写入 {path}；仅凭本轮不知道其他文件状态。",
            "reasons": [{"text": "本轮写入通过", "kind": "sourced", "ref": "step:t1"}],
        }

    model = ScriptedModel(
        [
            plan("stage1.txt"),
            summary("stage1.txt"),
            _decision("continue", reason="继续", next_focus="下一步", refs=["epoch:1/step:t1"]),
            plan("stage2.txt"),
            summary("stage2.txt"),
            _decision("continue", reason="继续", next_focus="下一步", refs=["epoch:2/step:t1"]),
            plan("stage3.txt"),
            summary("stage3.txt"),
            _decision("done", reason="完成", refs=["epoch:1/step:t1", "epoch:3/step:t1"]),
        ]
    )
    app = build_pes(tmp_path, model=model, with_mcp=False)
    try:
        view = app.jobs.submit(JobSpec(goal="依次创建三个文件"))
        assert view.status == "completed" and view.epochs_used == 3
        # Epoch3 的 Planning 能看到前两轮累计的已验行动参数，而不是只有最新局部 Summary。
        e3_plan_prompt = model.calls[6][1]
        assert "[VERIFIED EVIDENCE INDEX]" in e3_plan_prompt
        assert "args_excerpt" in e3_plan_prompt
        assert '"path":"stage1.txt"' in e3_plan_prompt
        assert '"path":"stage2.txt"' in e3_plan_prompt
        assert "仅是本 Epoch 的局部解读" in e3_plan_prompt
        assert "不是累计进度" in e3_plan_prompt
        # 当前运行的新 Checkpoint 有真实动作参数，且被 TaskState/Context Pack 使用。
        assert view.checkpoints[0]["steps"][0]["args_digest"]
    finally:
        app.close()


def test_epoch_failure_propagates_to_job_without_outer_retry(tmp_path: Path) -> None:
    model = ScriptedModel([])
    app = build_pes(tmp_path, model=model, with_mcp=False)
    try:
        view = app.jobs.submit(JobSpec(goal="模型永远不可用"))
        assert view.status == "failed" and view.outcome == "failed"
        assert view.reason == "epoch_failed:plan_unavailable"
        assert view.epochs_used == 1
        assert len(model.calls) == 3  # 既有 max_plan_attempts=3 的规划重试仍发生；Job 层不再额外重试
        job_events = app.store.read(job_id=view.job_id)
        assert [e.type for e in job_events] == [
            EventType.JOB_STARTED,
            EventType.JOB_EPOCH_STARTED,
            EventType.JOB_FINISHED,
        ]
        assert job_events[-1].payload["reason"] == "epoch_failed:plan_unavailable"
    finally:
        app.close()


def test_max_epochs_override_cannot_exceed_configured_cap_or_unknown_job(tmp_path: Path) -> None:
    app = build_pes(tmp_path, model=ScriptedModel([]), with_mcp=False)
    try:
        with pytest.raises(ValueError, match="max_epochs"):
            app.jobs.submit(JobSpec(goal="x", max_epochs=app.config.budget.max_epochs + 1))
        with pytest.raises(ValueError, match="max_epochs"):
            app.jobs.submit(JobSpec(goal="x", max_epochs=0))
        with pytest.raises(KeyError):
            app.jobs.view("job_missing")
        assert app.store.read() == []
    finally:
        app.close()
