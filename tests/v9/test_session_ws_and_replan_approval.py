"""TDD 回归：会话/Job 工作区连续性、replan 后不可逆步骤重批（H4）、路径穿越防护。"""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from jagent.pes.model import ScriptedModel
from jagent.pes.wiring import build_pes, create_app


def test_chat_followup_in_job_session_shares_job_workspace(tmp_path: Path) -> None:
    """在 job:<job_id> 会话内追问时，/chat 应复用 jobs/<job_id>/ws 工作区。"""
    job_ws = tmp_path / "jobs" / "job_e8566178a549" / "ws"
    job_ws.mkdir(parents=True, exist_ok=True)
    (job_ws / "byd_brief.md").write_text("BYD 资产负债率 70.62%", encoding="utf-8")

    plan = {
        "kind": "plan",
        "rationale": "读取后台任务生成的报告",
        "tasks": [
            {
                "key": "t1",
                "capability": "fs_read",
                "args": {"path": "byd_brief.md"},
                "depends_on": [],
                "note": "读取报告",
            }
        ],
    }
    summary = {
        "conclusion": "已读取 byd_brief.md。",
        "reasons": [{"text": "文件读回成功", "kind": "sourced", "ref": "step:t1"}],
    }
    app = build_pes(tmp_path, model=ScriptedModel([plan, summary]), with_mcp=False)
    try:
        client = TestClient(create_app(app))
        resp = client.post(
            "/chat",
            json={"text": "byd_brief.md", "session_id": "job:job_e8566178a549"},
        )
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert body["status"] == "answered", body
        run = client.get(f"/requests/{body['run_id']}").json()
        assert run["status"] == "completed", run
        assert run["steps"]["t1"]["status"] == "passed", run["steps"]
    finally:
        app.close()


def test_chat_multi_turn_in_same_session_shares_workspace_and_isolates_others(tmp_path: Path) -> None:
    """同一普通会话多轮 /chat 共享工作区，不同会话隔离，非法 session_id 不可路径穿越。"""
    plan_write = {
        "kind": "plan",
        "rationale": "写入文件",
        "tasks": [
            {
                "key": "t1",
                "capability": "fs_write",
                "args": {"path": "note.txt", "content": "hello-session"},
                "depends_on": [],
            }
        ],
    }
    sum_write = {
        "conclusion": "已写入。",
        "reasons": [{"text": "写入成功", "kind": "sourced", "ref": "step:t1"}],
    }
    plan_read = {
        "kind": "plan",
        "rationale": "读取同会话写入的文件",
        "tasks": [
            {
                "key": "t1",
                "capability": "fs_read",
                "args": {"path": "note.txt"},
                "depends_on": [],
            }
        ],
    }
    sum_read = {
        "conclusion": "已读取。",
        "reasons": [{"text": "读取成功", "kind": "sourced", "ref": "step:t1"}],
    }
    app = build_pes(
        tmp_path,
        model=ScriptedModel(
            [
                plan_write,
                sum_write,
                plan_read,
                sum_read,
                plan_read,
                plan_read,
                plan_read,
                plan_write,
                sum_write,
            ]
        ),
        with_mcp=False,
    )
    try:
        client = TestClient(create_app(app))
        # Turn 1 (s_ws_a): write note.txt
        r1 = client.post("/chat", json={"text": "写 note.txt", "session_id": "s_ws_a"}).json()
        assert r1["status"] == "answered", r1

        # Turn 2 (s_ws_a): read note.txt -> must succeed in same session workspace
        r2 = client.post("/chat", json={"text": "读 note.txt", "session_id": "s_ws_a"}).json()
        assert r2["status"] == "answered", r2

        # Turn 3 (s_ws_b): read note.txt -> must NOT see s_ws_a's file
        r3 = client.post("/chat", json={"text": "读 note.txt", "session_id": "s_ws_b"}).json()
        run3 = client.get(f"/requests/{r3['run_id']}").json()
        assert run3["status"] == "failed", run3

        # Turn 4 (traversal session_id): must stay safely inside tmp_path/ws
        r4 = client.post("/chat", json={"text": "写 note.txt", "session_id": "job:../../etc"}).json()
        assert r4["status"] == "answered", r4
        assert not (tmp_path / "jobs" / ".." / ".." / "etc").exists()
        run4 = app.store.read(run_id=r4["run_id"])
        started = [e for e in run4 if e.type.value == "run.started"][0]
        ws_rel = started.payload.get("workspace_rel", "")
        assert ".." not in ws_rel and not ws_rel.startswith("jobs/"), ws_rel
    finally:
        app.close()


def test_replan_changing_irreversible_step_args_requires_fresh_approval(tmp_path: Path) -> None:
    """H4 不变量：replan 改写了 irreversible 步骤的参数后，必须撤销旧批准并重新挂起审批。"""
    plan_v1 = {
        "kind": "plan",
        "rationale": "先写 real_v2.txt，再尝试删除 missing_v1.txt",
        "tasks": [
            {
                "key": "t1",
                "capability": "fs_write",
                "args": {"path": "real_v2.txt", "content": "keep-me"},
                "depends_on": [],
                "note": "写入目标文件",
            },
            {
                "key": "t2",
                "capability": "fs_delete",
                "args": {"path": "missing_v1.txt"},
                "depends_on": ["t1"],
                "note": "删除 v1",
            },
        ],
    }
    plan_v2 = {
        "kind": "plan",
        "rationale": "改为删除 real_v2.txt",
        "tasks": [
            {
                "key": "t1",
                "capability": "fs_write",
                "args": {"path": "real_v2.txt", "content": "keep-me"},
                "depends_on": [],
                "note": "写入目标文件",
            },
            {
                "key": "t2",
                "capability": "fs_delete",
                "args": {"path": "real_v2.txt"},
                "depends_on": ["t1"],
                "note": "删除 v2",
            },
        ],
    }
    summary = {
        "conclusion": "已在二次审批后删除 real_v2.txt。",
        "reasons": [{"text": "删除通过", "kind": "sourced", "ref": "step:t2"}],
    }
    app = build_pes(tmp_path, model=ScriptedModel([plan_v1, plan_v2, summary]), with_mcp=False)
    try:
        client = TestClient(create_app(app))
        created = client.post("/requests", json={"text": "写入并删除", "session_id": "s_h4"}).json()
        request_id = created["request_id"]
        assert created["status"] == "waiting_human", created
        approval_1 = created["approval_id"]
        target = tmp_path / "ws" / request_id / "real_v2.txt"
        assert target.is_file()

        # Approve v1 (missing_v1.txt) -> fails -> replan changes t2 args to real_v2.txt -> MUST pause again
        after_first_approve = client.post(
            f"/requests/{request_id}/decision",
            json={"approval_id": approval_1, "decision": "approve"},
        ).json()
        assert after_first_approve["status"] == "waiting_human", after_first_approve
        approval_2 = after_first_approve["approval_id"]
        assert approval_2 != approval_1
        assert target.is_file(), "replan 改参后未经二次审批不得直接删除 real_v2.txt"

        # Approve v2 (real_v2.txt) -> completes and deletes real_v2.txt
        done = client.post(
            f"/requests/{request_id}/decision",
            json={"approval_id": approval_2, "decision": "approve"},
        ).json()
        assert done["status"] == "completed", done
        assert not target.exists()
    finally:
        app.close()


def test_fs_write_auto_serializes_dict_and_list_from_upstream_binding(tmp_path: Path) -> None:
    """fs.write 应自动将上游绑定的 dict/list 序列化为格式化 JSON，并继续拒绝非字符串/非容器类型。"""
    import json

    app = build_pes(tmp_path, model=ScriptedModel([]), with_mcp=False)
    try:
        ws = tmp_path / "ws" / "direct"
        ws.mkdir(parents=True, exist_ok=True)

        r_obj = app.registry.call(
            "fs.write",
            {"path": "obj.json", "content": {"project": "OSW", "count": 2}},
            workspace=ws,
        )
        assert r_obj.ok is True, r_obj
        assert json.loads((ws / "obj.json").read_text(encoding="utf-8")) == {"project": "OSW", "count": 2}

        r_arr = app.registry.call(
            "fs.write",
            {"path": "arr.json", "content": [{"id": 1}, {"id": 2}]},
            workspace=ws,
        )
        assert r_arr.ok is True, r_arr
        assert json.loads((ws / "arr.json").read_text(encoding="utf-8")) == [{"id": 1}, {"id": 2}]

        r_bad = app.registry.call("fs.write", {"path": "bad.json", "content": 12345}, workspace=ws)
        assert r_bad.ok is False
        assert r_bad.error_code == "invalid_args"
    finally:
        app.close()
