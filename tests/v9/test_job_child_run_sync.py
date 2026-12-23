"""子 Run 端点（/runs/* 与 /requests/*）审批/澄清/取消后自动唤醒父 Job 回归测试。"""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from jagent.pes.model import ScriptedModel
from jagent.pes.wiring import build_pes, create_app


def test_approving_job_child_run_via_runs_endpoint_resumes_parent_job(tmp_path: Path) -> None:
    plan_write_delete = {
        "kind": "plan",
        "rationale": "写入后删除临时文件",
        "tasks": [
            {"key": "t1", "capability": "fs_write", "args": {"path": "tmp.txt", "content": "x"}, "depends_on": []},
            {"key": "t2", "capability": "fs_delete", "args": {"path": "tmp.txt"}, "depends_on": ["t1"]},
        ],
    }
    sum_epoch1 = {
        "conclusion": "已删除临时文件。",
        "reasons": [{"text": "fs.delete 完成", "kind": "sourced", "ref": "step:t2"}],
    }
    dec_continue = {
        "decision": "continue",
        "reason": "还需写入最终文件",
        "evidence_refs": ["epoch:1/step:t2"],
        "next_focus": "写入 final.txt",
    }
    plan_final = {
        "kind": "plan",
        "rationale": "写入 final.txt",
        "tasks": [
            {"key": "t1", "capability": "fs_write", "args": {"path": "final.txt", "content": "ok"}, "depends_on": []}
        ],
    }
    sum_epoch2 = {
        "conclusion": "已写入 final.txt。",
        "reasons": [{"text": "fs.write 完成", "kind": "sourced", "ref": "step:t1"}],
    }
    dec_done = {
        "decision": "done",
        "reason": "两轮均已完成",
        "evidence_refs": ["epoch:1/step:t2", "step:t1"],
        "next_focus": "",
    }
    model = ScriptedModel([plan_write_delete, sum_epoch1, dec_continue, plan_final, sum_epoch2, dec_done])
    app = build_pes(tmp_path, model=model, with_mcp=False)
    try:
        assert app.job_executor is not None
        client = TestClient(create_app(app))
        created = client.post("/jobs", json={"goal": "先删后写", "max_epochs": 2, "background": True})
        assert created.status_code == 202
        job_id = created.json()["job_id"]

        paused = app.job_executor.wait(job_id, timeout=10.0)
        assert paused.status == "waiting_human"
        assert paused.waiting_kind == "approval"
        epoch_run_id = paused.epochs[-1].epoch_run_id

        res = client.post(f"/runs/{epoch_run_id}/decision", json={"decision": "approve"})
        assert res.status_code == 200

        done = app.job_executor.wait(job_id, timeout=10.0)
        assert done.status == "completed"
        assert done.epochs_used == 2
    finally:
        app.close()


def test_answering_job_child_run_via_requests_endpoint_resumes_parent_job(tmp_path: Path) -> None:
    clarify_reply = {"kind": "clarify", "question": "要列出哪个目录？", "options": ["."]}
    plan_list = {
        "kind": "plan",
        "rationale": "列当前目录",
        "tasks": [{"key": "t1", "capability": "fs_list", "args": {"path": "."}, "depends_on": []}],
    }
    sum_ok = {
        "conclusion": "已列目录。",
        "reasons": [{"text": "fs.list 完成", "kind": "sourced", "ref": "step:t1"}],
    }
    dec_done = {
        "decision": "done",
        "reason": "目录已列出",
        "evidence_refs": ["step:t1"],
        "next_focus": "",
    }
    model = ScriptedModel([clarify_reply, plan_list, sum_ok, dec_done])
    app = build_pes(tmp_path, model=model, with_mcp=False)
    try:
        assert app.job_executor is not None
        client = TestClient(create_app(app))
        created = client.post("/jobs", json={"goal": "查看目录", "max_epochs": 2, "background": True})
        assert created.status_code == 202
        job_id = created.json()["job_id"]

        paused = app.job_executor.wait(job_id, timeout=10.0)
        assert paused.status == "waiting_human"
        assert paused.waiting_kind == "clarify"
        epoch_run_id = paused.epochs[-1].epoch_run_id

        res = client.post(f"/requests/{epoch_run_id}/answer", json={"text": "列当前目录"})
        assert res.status_code == 200

        done = app.job_executor.wait(job_id, timeout=10.0)
        assert done.status == "completed"
    finally:
        app.close()


def test_cancelling_job_child_run_via_runs_endpoint_settles_parent_job(tmp_path: Path) -> None:
    plan_delete = {
        "kind": "plan",
        "rationale": "删除文件触发审批",
        "tasks": [{"key": "t1", "capability": "fs_delete", "args": {"path": "x.txt"}, "depends_on": []}],
    }
    model = ScriptedModel([plan_delete])
    app = build_pes(tmp_path, model=model, with_mcp=False)
    try:
        assert app.job_executor is not None
        client = TestClient(create_app(app))
        created = client.post("/jobs", json={"goal": "删除文件", "max_epochs": 2, "background": True})
        assert created.status_code == 202
        job_id = created.json()["job_id"]

        paused = app.job_executor.wait(job_id, timeout=10.0)
        assert paused.status == "waiting_human"
        epoch_run_id = paused.epochs[-1].epoch_run_id

        res = client.post(f"/runs/{epoch_run_id}/cancel", json={"reason": "不删了"})
        assert res.status_code == 200

        cancelled = app.job_executor.wait(job_id, timeout=10.0)
        assert cancelled.status == "cancelled"
    finally:
        app.close()
