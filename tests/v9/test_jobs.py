"""E5 宏观多轮 Wave 1：Job 事件契约、纯投影、Checkpoint、继续决策校验。"""

from __future__ import annotations

import json
from dataclasses import asdict
from pathlib import Path

import pytest

from jagent.pes.config import load_config
from jagent.pes.contracts import Budget, EventDraft, EventType, digest_of
from jagent.pes.harness.store import EventStore
from jagent.pes.harness.writer import Writer
from jagent.pes.jobs import (
    CHECKPOINT_CONTEXT_CHARS,
    CHECKPOINT_OBSERVATION_CHARS,
    DecisionEvidenceScope,
    DecisionRejection,
    JobDecision,
    build_checkpoint,
    decision_is_valid,
    format_checkpoint_context,
    parse_job_decision,
    parse_job_decision_detailed,
    project_job,
)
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


def _append_job_lifecycle(store: EventStore) -> list:
    writer = Writer(store, "job:scope")
    events = []
    events.append(
        writer.emit(
            EventType.JOB_STARTED,
            {"job_id": "job_abc", "goal": "修复登录鉴权 bug，让测试通过", "max_epochs": 2},
        )
    )
    events.append(
        writer.emit(
            EventType.JOB_EPOCH_STARTED,
            {"job_id": "job_abc", "epoch": 1, "epoch_run_id": "req_epoch1"},
        )
    )
    events.append(
        writer.emit(
            EventType.JOB_CHECKPOINT,
            {
                "job_id": "job_abc",
                "epoch": 1,
                "checkpoint": {"epoch": 1, "digest": "cp_digest_1"},
                "checkpoint_digest": "cp_digest_1",
            },
        )
    )
    events.append(
        writer.emit(
            EventType.JOB_DECIDED,
            {
                "job_id": "job_abc",
                "epoch": 1,
                "decision": "continue",
                "reason": "还差修复与验证",
                "evidence_refs": ["step:t1"],
                "next_focus": "修 token 校验并跑测试",
            },
        )
    )
    events.append(
        writer.emit(
            EventType.JOB_EPOCH_STARTED,
            {"job_id": "job_abc", "epoch": 2, "epoch_run_id": "req_epoch2"},
        )
    )
    events.append(
        writer.emit(
            EventType.MODEL_CALLED,
            {
                "job_id": "job_abc",
                "purpose": "job.decide",
                "tokens_in": 120,
                "tokens_out": 30,
                "duration_ms": 15,
            },
        )
    )
    events.append(
        writer.emit(
            EventType.JOB_CHECKPOINT,
            {
                "job_id": "job_abc",
                "epoch": 2,
                "checkpoint": {"epoch": 2, "digest": "cp_digest_2"},
                "checkpoint_digest": "cp_digest_2",
            },
        )
    )
    events.append(
        writer.emit(
            EventType.JOB_DECIDED,
            {
                "job_id": "job_abc",
                "epoch": 2,
                "decision": "done",
                "reason": "测试全部通过",
                "evidence_refs": ["step:t1"],
                "next_focus": "",
            },
        )
    )
    events.append(
        writer.emit(
            EventType.JOB_FINISHED,
            {
                "job_id": "job_abc",
                "outcome": "completed",
                "reason": "测试全部通过",
                "epochs_used": 2,
            },
        )
    )
    return events


def test_job_event_contract_scopes_by_job_and_rejects_run_id(tmp_path: Path) -> None:
    store = EventStore(tmp_path / "events.db")
    try:
        events = _append_job_lifecycle(store)
        assert store.read(job_id="job_abc") == events
        assert store.read(run_id="job_abc") == []  # job_id 不是 run 身份
        assert all(event.session_id == "job:scope" for event in events)

        writer = Writer(store, "job:scope")
        with pytest.raises(ValueError, match="must not carry run_id"):
            writer.emit(
                EventType.JOB_STARTED,
                {"job_id": "job_bad", "goal": "x", "max_epochs": 1, "run_id": "req_1"},
            )
        with pytest.raises(ValueError, match="is missing goal"):
            writer.emit(EventType.JOB_STARTED, {"job_id": "job_bad", "max_epochs": 1})
        with pytest.raises(ValueError, match="job_id must be a non-empty string"):
            writer.emit(EventType.JOB_STARTED, {"job_id": "", "goal": "x", "max_epochs": 1})
        # 被拒绝的草稿绝不落账
        assert store.read(job_id="job_bad") == []
    finally:
        store.close()


def test_project_job_replays_lifecycle_and_terminal_absorbs(tmp_path: Path) -> None:
    store = EventStore(tmp_path / "events.db")
    try:
        events = _append_job_lifecycle(store)
        view = project_job(events)
        assert view.job_id == "job_abc"
        assert view.goal == "修复登录鉴权 bug，让测试通过"
        assert view.max_epochs == 2
        assert view.status == "completed" and view.terminal is True
        assert view.outcome == "completed" and view.epochs_used == 2
        assert [e.epoch for e in view.epochs] == [1, 2]
        assert view.epochs[0].decision == "continue"
        assert view.epochs[1].next_focus == ""
        assert view.epochs[1].evidence_refs == ["step:t1"]
        assert view.epochs[0].checkpoint_digest == "cp_digest_1"
        assert [cp["digest"] for cp in view.checkpoints] == ["cp_digest_1", "cp_digest_2"]
        assert len(view.model_calls) == 1 and view.model_calls[0]["purpose"] == "job.decide"
        assert project_job(events).to_dict() == view.to_dict()  # 重放一致

        # 终态之后追加的事件不改变投影
        late = store.append(
            [
                # 用直接 append 绕过 JobRunner 终态守卫，专测投影本身的终态吸收
                EventDraft(
                    EventType.JOB_DECIDED,
                    {"job_id": "job_abc", "epoch": 2, "decision": "continue", "reason": "late"},
                    "job:scope",
                )
            ]
        )
        after = project_job([*events, *late])
        assert after.to_dict() == view.to_dict()
    finally:
        store.close()


def test_project_job_active_prefix_has_no_terminal(tmp_path: Path) -> None:
    store = EventStore(tmp_path / "events.db")
    try:
        events = _append_job_lifecycle(store)
        view = project_job(events[:4])
        assert view.terminal is False and view.status == "active"
        assert len(view.epochs) == 1 and view.epochs[0].decision == "continue"
        assert view.current_epoch is not None and view.current_epoch.epoch == 1
        assert view.checkpoints[0]["digest"] == "cp_digest_1"
    finally:
        store.close()


def test_build_checkpoint_from_real_completed_run_is_deterministic(tmp_path: Path) -> None:
    app = build_pes(tmp_path, model=ScriptedModel([PLAN_LIST, SUMMARY_LIST]), with_mcp=False)
    try:
        outcome = app.pipeline.handle(RequestSpec(text="列出目录", session_id="s_checkpoint"))
        assert outcome.status == "completed"
        run_events = app.store.read(run_id=outcome.request_id)
        cp = build_checkpoint(run_events, epoch=1, run_id=outcome.request_id)
        assert cp["epoch"] == 1 and cp["run_id"] == outcome.request_id
        assert cp["plan_digest"] == outcome.view.plan_digest
        assert cp["prior_digest"] == ""
        assert cp["summary"]["conclusion"] == "已列出工作区根目录。"
        assert cp["summary"]["reasons"][0]["ref"] == "step:t1"
        assert len(cp["steps"]) == 1
        step = cp["steps"][0]
        assert step["id"] == "t1" and step["tool"] == "fs.list"
        assert step["verification"] == outcome.view.steps["t1"].verification
        assert step["artifact_ids"] == list(outcome.view.steps["t1"].artifacts)
        assert step["artifact_ids"], "fs.list 的真实观测会落产物库"
        assert any(item["artifact_id"] == step["artifact_ids"][0] for item in cp["artifacts"])
        assert isinstance(step["observations_excerpt"], str)
        assert len(step["observations_excerpt"]) <= CHECKPOINT_OBSERVATION_CHARS
        assert len(step["args_digest"]) == 64
        assert '"path":"."' in step["args_excerpt"] and len(step["args_excerpt"]) <= 300
        body = {key: value for key, value in cp.items() if key != "digest"}
        assert cp["digest"] == digest_of(body) and len(cp["digest"]) == 64

        cp_again = build_checkpoint(run_events, epoch=1, run_id=outcome.request_id)
        assert cp_again == cp
        cp_next = build_checkpoint(run_events, epoch=2, run_id=outcome.request_id, prior_digest=cp["digest"])
        assert cp_next["digest"] != cp["digest"]
        assert cp_next["prior_digest"] == cp["digest"]
    finally:
        app.close()


def test_checkpoint_args_are_redacted_bounded_and_digest_identified(tmp_path: Path) -> None:
    secret = "sk-ABCDEF1234567890"
    plan = {
        "kind": "plan",
        "rationale": "写入脱敏验证文件",
        "tasks": [
            {
                "key": "t1",
                "capability": "fs_write",
                "args": {"path": "secret.txt", "content": f"prefix {secret} " + "长" * 500},
                "depends_on": [],
            }
        ],
    }
    app = build_pes(
        tmp_path,
        model=ScriptedModel([plan, SUMMARY_LIST]),
        with_mcp=False,
    )
    try:
        outcome = app.pipeline.handle(RequestSpec(text="写秘密文件", session_id="s_secret_args"))
        assert outcome.status == "completed"
        events = app.store.read(run_id=outcome.request_id)
        cp = build_checkpoint(events, epoch=1, run_id=outcome.request_id, redact_rules=load_config().redact)
        step = cp["steps"][0]
        assert secret not in step["args_excerpt"] and "<redacted>" in step["args_excerpt"]
        assert '"path":"secret.txt"' in step["args_excerpt"]
        assert len(step["args_excerpt"]) <= 300
        assert len(step["args_digest"]) == 64
        assert cp == build_checkpoint(events, epoch=1, run_id=outcome.request_id, redact_rules=load_config().redact)
    finally:
        app.close()


def test_build_checkpoint_rejects_incomplete_or_empty_run() -> None:
    with pytest.raises(ValueError, match="completed"):
        build_checkpoint([], epoch=1, run_id="req_x")


def test_checkpoint_context_is_labeled_bounded_and_includes_next_focus() -> None:
    checkpoint = {
        "epoch": 1,
        "run_id": "req_epoch1",
        "digest": "cp_1",
        "prior_digest": "",
        "plan_digest": "plan_1",
        "summary": {"conclusion": "定位到 token 校验问题", "reasons": []},
        "steps": [
            {
                "id": "t1",
                "tool": "fs.read",
                "verification": "execution_only",
                "artifact_ids": ["art_1"],
                "observations_excerpt": '{"ok":true,"data":"AUTH_SOURCE_EXCERPT"}',
            }
        ],
        "artifacts": [{"artifact_id": "art_1", "sha256": "abc123"}],
    }
    context = format_checkpoint_context(checkpoint, next_focus="修复 token 校验并跑测试")
    assert "模型解读" in context and "untrusted" in context.lower()
    assert "定位到 token 校验问题" in context
    assert "t1" in context and "fs.read" in context and "execution_only" in context
    assert "AUTH_SOURCE_EXCERPT" in context
    assert "art_1" in context and "abc123" in context
    assert "next_focus" in context and "修复 token 校验并跑测试" in context
    assert context == format_checkpoint_context(checkpoint, next_focus="修复 token 校验并跑测试")

    huge = {**checkpoint, "summary": {"conclusion": "长" * 30_000, "reasons": []}}
    bounded = format_checkpoint_context(huge, next_focus="提示" * 5000)
    assert len(bounded) <= CHECKPOINT_CONTEXT_CHARS
    assert "已截断" in bounded


def _checkpoint_for_decision() -> dict:
    return {
        "steps": [
            {"id": "t1", "status": "passed"},
            {"id": "t2", "status": "failed"},
        ],
        "artifacts": [{"artifact_id": "art_1", "sha256": "abc"}],
    }


def test_parse_job_decision_accepts_valid_done_and_requires_current_evidence() -> None:
    checkpoint = _checkpoint_for_decision()
    valid = {
        "decision": "done",
        "reason": "验证通过",
        "evidence_refs": ["step:t1", "artifact:art_1"],
        "next_focus": "",
    }
    parsed = parse_job_decision(json.dumps(valid), checkpoint)
    assert parsed == JobDecision(
        decision="done",
        reason="验证通过",
        evidence_refs=("step:t1", "artifact:art_1"),
        next_focus="",
    )
    assert decision_is_valid(parsed, checkpoint)

    for refs in ([], ["step:t2"], ["step:not_exist"], ["artifact:missing"], ["garbage"]):
        bad = {**valid, "evidence_refs": refs}
        assert parse_job_decision(json.dumps(bad), checkpoint) is None, refs

    # 非字符串数组、未知 decision、空 reason 都不是合法契约
    for bad in (
        {**valid, "evidence_refs": "step:t1"},
        {**valid, "evidence_refs": [123]},
        {**valid, "decision": "maybe"},
        {**valid, "reason": "   "},
    ):
        assert parse_job_decision(json.dumps(bad), checkpoint) is None
    assert parse_job_decision("not json", checkpoint) is None


def test_parse_job_decision_continue_blocked_requirements() -> None:
    checkpoint = _checkpoint_for_decision()
    cont = parse_job_decision(
        json.dumps(
            {
                "decision": "continue",
                "reason": "还差修复",
                "next_focus": "修复 token 校验并跑测试",
                "evidence_refs": ["step:t1"],
            }
        ),
        checkpoint,
    )
    assert cont is not None and cont.decision == "continue"
    assert cont.next_focus == "修复 token 校验并跑测试"
    assert (
        parse_job_decision(json.dumps({"decision": "continue", "reason": "还差修复", "next_focus": "  "}), checkpoint)
        is None
    )
    assert (
        parse_job_decision(
            json.dumps({"decision": "continue", "reason": "还差修复", "next_focus": "x", "evidence_refs": ["step:t2"]}),
            checkpoint,
        )
        is None
    )

    blocked = parse_job_decision(
        json.dumps({"decision": "blocked", "reason": "需要用户提供生产环境访问权限"}), checkpoint
    )
    assert blocked == JobDecision(
        decision="blocked", reason="需要用户提供生产环境访问权限", evidence_refs=(), next_focus=""
    )
    assert parse_job_decision(json.dumps({"decision": "blocked", "reason": ""}), checkpoint) is None


def test_decision_evidence_scope_accepts_old_committed_refs_but_done_requires_current() -> None:
    first = {
        "epoch": 1,
        "steps": [{"id": "t1", "status": "passed", "artifact_ids": ["old_art"]}],
        "artifacts": [{"artifact_id": "old_art"}],
    }
    current = {
        "epoch": 2,
        "steps": [{"id": "t1", "status": "passed", "artifact_ids": ["new_art"]}],
        "artifacts": [{"artifact_id": "new_art"}],
    }
    from jagent.pes.jobs import JobView

    scope = DecisionEvidenceScope.from_view(JobView(checkpoints=[first, current]))

    # 真实失败复现：decider 可以引用当前证据 + 已提交的旧 Epoch 证据。
    continue_text = json.dumps(
        {
            "decision": "continue",
            "reason": "还差第三阶段",
            "evidence_refs": ["epoch:2/step:t1", "artifact:old_art"],
            "next_focus": "创建 phase3.txt",
        }
    )
    parsed = parse_job_decision_detailed(continue_text, scope)
    assert isinstance(parsed, JobDecision) and parsed.decision == "continue"

    done = {
        "decision": "done",
        "reason": "完成了",
        "evidence_refs": ["epoch:1/step:t1", "epoch:2/step:t1"],
        "next_focus": "",
    }
    assert isinstance(parse_job_decision_detailed(json.dumps(done), scope), JobDecision)
    assert parse_job_decision_detailed(json.dumps({**done, "evidence_refs": []}), scope) == DecisionRejection(
        code="done_missing_evidence", reply_excerpt=json.dumps({**done, "evidence_refs": []})
    )
    old_only = parse_job_decision_detailed(json.dumps({**done, "evidence_refs": ["epoch:1/step:t1"]}), scope)
    assert isinstance(old_only, DecisionRejection)
    assert old_only.code == "done_missing_current_evidence"

    unknown = parse_job_decision_detailed(
        json.dumps({**done, "evidence_refs": ["epoch:1/step:t1", "artifact:hallucinated"]}), scope
    )
    assert isinstance(unknown, DecisionRejection)
    assert unknown.code == "unknown_evidence_refs" and unknown.invalid_refs == ("artifact:hallucinated",)
    # 裸 step:t1 只指当前 Epoch，不能借裸名引用旧 Epoch。
    assert all(ref != "step:t1" for ref in scope.cumulative_refs)
    assert "step:t1" in scope.current_epoch_refs


def test_max_epochs_budget_defaults_and_is_strictly_validated() -> None:
    budget = load_config().budget
    assert budget.max_epochs == 6
    raw = asdict(Budget())
    for value in (0, -1, True, "3"):
        with pytest.raises(ValueError):
            Budget.from_mapping({**raw, "max_epochs": value})
    assert Budget.from_mapping({**raw, "max_epochs": 5}).max_epochs == 5


def test_global_wall_budget_is_five_minutes() -> None:
    assert Budget().max_wall_s == 300.0
    assert load_config().budget.max_wall_s == 300.0
