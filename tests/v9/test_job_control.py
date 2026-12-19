"""E5 宏观多轮 Wave 3：审批/澄清恢复、取消与最小 HTTP API。"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from jagent.pes.contracts import EventType
from jagent.pes.job_runner import JobSpec
from jagent.pes.model import ModelReply, ScriptedModel
from jagent.pes.projection import project
from jagent.pes.wiring import build_pes, create_app

PLAN_WRITE = {
    "kind": "plan",
    "rationale": "创建文件",
    "tasks": [
        {
            "key": "t1",
            "capability": "fs_write",
            "args": {"path": "to_delete.txt", "content": "DELETE-ME"},
            "depends_on": [],
        }
    ],
}
PLAN_WRITE_DELETE = {
    "kind": "plan",
    "rationale": "先写再删，删除前等人工审批",
    "tasks": [
        {
            "key": "t1",
            "capability": "fs_write",
            "args": {"path": "to_delete.txt", "content": "DELETE-ME"},
            "depends_on": [],
        },
        {"key": "t2", "capability": "fs_delete", "args": {"path": "to_delete.txt"}, "depends_on": ["t1"]},
    ],
}
SUMMARY_WRITE = {
    "conclusion": "已写入 to_delete.txt。",
    "reasons": [{"text": "fs.write 写入成功且读回一致", "kind": "sourced", "ref": "step:t1"}],
}
SUMMARY_DELETE = {
    "conclusion": "已写入并在批准后删除 to_delete.txt。",
    "reasons": [
        {"text": "fs.write 写入成功", "kind": "sourced", "ref": "step:t1"},
        {"text": "fs.delete 在批准后执行成功", "kind": "sourced", "ref": "step:t2"},
    ],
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


def _decision(decision: str, *, reason: str, refs: list[str] | None = None, next_focus: str = "") -> ModelReply:
    payload = {"decision": decision, "reason": reason, "evidence_refs": refs or [], "next_focus": next_focus}
    return ModelReply(text=json.dumps(payload, ensure_ascii=False), tokens_in=10, tokens_out=4)


def test_job_pauses_for_approval_and_resumes_same_epoch_then_finishes(tmp_path: Path) -> None:
    model = ScriptedModel(
        [
            PLAN_WRITE_DELETE,
            SUMMARY_DELETE,
            _decision("done", reason="批准后删除完成", refs=["step:t2"]),
        ]
    )
    app = build_pes(tmp_path, model=model, with_mcp=False)
    try:
        paused = app.jobs.submit(JobSpec(goal="创建后删除 to_delete.txt"))
        assert paused.status == "waiting_human" and paused.waiting_kind == "approval"
        assert paused.terminal is False and paused.epochs_used == 1
        run_id = paused.epochs[0].epoch_run_id
        run_view = project(app.store.read(run_id=run_id))
        assert run_view.status == "waiting_human" and len(run_view.approvals) == 1
        target = tmp_path / "jobs" / paused.job_id / "ws" / "to_delete.txt"
        assert target.read_text(encoding="utf-8") == "DELETE-ME"
        assert len(model.calls) == 1  # summary 尚未发生

        with pytest.raises(ValueError, match="waiting for approval"):
            app.jobs.answer(paused.job_id, text="不相干")

        done = app.jobs.decide(paused.job_id, decision="approve")
        assert done.status == "completed" and done.terminal is True
        assert done.epochs_used == 1 and len(done.epochs) == 1
        assert done.epochs[0].epoch_run_id == run_id  # 恢复的是同一个 Epoch
        assert not target.exists()
        assert len(model.calls) == 3  # 原 plan → 恢复后的 summary → job decider
        run_view2 = project(app.store.read(run_id=run_id))
        assert run_view2.status == "completed"
        assert done.epochs[0].evidence_refs == ["step:t2"]
        assert [e.type for e in app.store.read(job_id=paused.job_id)][-1] is EventType.JOB_FINISHED
    finally:
        app.close()


def test_job_waiting_for_clarification_answers_and_continues_same_epoch(tmp_path: Path) -> None:
    clarify = {
        "kind": "clarify",
        "question": "要写入什么内容？",
        "options": ["hello"],
    }
    model = ScriptedModel(
        [
            clarify,
            PLAN_WRITE,
            SUMMARY_WRITE,
            _decision("done", reason="写入完成", refs=["step:t1"]),
        ]
    )
    app = build_pes(tmp_path, model=model, with_mcp=False)
    try:
        paused = app.jobs.submit(JobSpec(goal="创建一个文件，内容我来补充"))
        assert paused.status == "waiting_human" and paused.waiting_kind == "clarify"
        assert paused.terminal is False and len(paused.epochs) == 1
        with pytest.raises(ValueError, match="waiting for clarification"):
            app.jobs.decide(paused.job_id, decision="approve")

        done = app.jobs.answer(paused.job_id, text="写入 hello")
        assert done.status == "completed", done
        assert done.epochs_used == 1  # 回答澄清不新开 Epoch
        assert len(model.calls) == 4
        target = tmp_path / "jobs" / paused.job_id / "ws" / "to_delete.txt"
        assert target.exists()
        events = app.store.read(run_id=paused.epochs[0].epoch_run_id)
        assert sum(e.type is EventType.CLARIFY_ASKED for e in events) == 1
        assert sum(e.type is EventType.CONTEXT_CREATED for e in events) == 1
    finally:
        app.close()


def test_job_cancel_while_waiting_approval_closes_run_and_job(tmp_path: Path) -> None:
    model = ScriptedModel([PLAN_WRITE_DELETE, SUMMARY_DELETE])
    app = build_pes(tmp_path, model=model, with_mcp=False)
    try:
        paused = app.jobs.submit(JobSpec(goal="创建后删除 to_delete.txt"))
        assert paused.status == "waiting_human"
        cancelled = app.jobs.cancel(paused.job_id, "用户不删了")
        assert cancelled.status == "cancelled" and cancelled.terminal is True
        assert cancelled.outcome == "cancelled" and cancelled.reason == "用户不删了"
        assert cancelled.epochs_used == 1
        target = tmp_path / "jobs" / paused.job_id / "ws" / "to_delete.txt"
        assert target.exists()  # 未批准，未执行删除
        events = app.store.read(run_id=paused.epochs[0].epoch_run_id)
        assert events[-1].type is EventType.RUN_CANCELLED
        assert len(model.calls) == 1  # 取消后没有 summary/decider
        # 重复取消是幂等的
        again = app.jobs.cancel(paused.job_id, "again")
        assert again.to_dict() == cancelled.to_dict()
    finally:
        app.close()


def test_job_http_api_submit_get_and_error_shapes(tmp_path: Path) -> None:
    model = ScriptedModel([PLAN_LIST, SUMMARY_LIST, _decision("done", reason="目录已列出", refs=["step:t1"])])
    app = build_pes(tmp_path, model=model, with_mcp=False)
    try:
        client = TestClient(create_app(app))
        response = client.post("/jobs", json={"goal": "列出目录"})
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["status"] == "completed" and body["outcome"] == "completed"
        assert body["goal"] == "列出目录" and body["epochs_used"] == 1
        assert len(body["checkpoints"]) == 1
        job_id = body["job_id"]
        got = client.get(f"/jobs/{job_id}")
        assert got.status_code == 200 and got.json()["job_id"] == job_id
        assert got.json()["status"] == "completed"
        assert client.get("/jobs/job_missing").status_code == 404
        bad = client.post("/jobs", json={"goal": "x", "max_epochs": 99})
        assert bad.status_code == 400
        empty = client.post("/jobs", json={"goal": "   "})
        assert empty.status_code == 400
        assert client.get("/api/nope").status_code == 404
    finally:
        app.close()


def test_job_api_maps_approval_decision_route(tmp_path: Path) -> None:
    model = ScriptedModel([PLAN_WRITE_DELETE, SUMMARY_DELETE, _decision("done", reason="批准后完成", refs=["step:t2"])])
    app = build_pes(tmp_path, model=model, with_mcp=False)
    try:
        client = TestClient(create_app(app))
        created = client.post("/jobs", json={"goal": "写后审批删除 to_delete.txt"})
        assert created.status_code == 200, created.text
        body = created.json()
        assert body["status"] == "waiting_human" and body["waiting_kind"] == "approval"
        job_id = body["job_id"]
        decided = client.post(f"/jobs/{job_id}/decision", json={"decision": "approve"})
        assert decided.status_code == 200, decided.text
        assert decided.json()["status"] == "completed"
        assert client.post(f"/jobs/{job_id}/decision", json={"decision": "approve"}).status_code == 409
    finally:
        app.close()
