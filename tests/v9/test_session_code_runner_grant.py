"""会话级 code_runner 授权：首次人工批准后，同一会话不再重复审批。"""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from jagent.pes.contracts import EventType
from jagent.pes.model import ScriptedModel
from jagent.pes.state import PesState
from jagent.pes.subagents.coderunner import CODE_RUNNER_TOOL
from jagent.pes.wiring import build_pes, create_app


def _code_runner_plan(value: int) -> dict:
    return {
        "kind": "plan",
        "rationale": f"计算 {value} 的平方并写入结果",
        "tasks": [
            {
                "key": "t1",
                "capability": "code_runner",
                "args": {"goal": f"计算 {value} 的平方", "inputs": {"value": value}},
                "depends_on": [],
            }
        ],
    }


def _code_runner_action() -> dict:
    return {
        "action": "run",
        "script_path": "square.py",
        "code": (
            "import json\n"
            "from pathlib import Path\n"
            "v = json.loads(Path('inputs/inputs.json').read_text(encoding='utf-8'))['value']\n"
            "Path('outputs').mkdir(exist_ok=True)\n"
            "Path('outputs/result.json').write_text(json.dumps({'square': v * v}), encoding='utf-8')\n"
        ),
        "final": True,
        "answer": "计算完成",
    }


def _summary(value: int) -> dict:
    return {
        "conclusion": f"已计算 {value} 的平方。",
        "reasons": [{"text": "code_runner 成功返回结果", "kind": "sourced", "ref": "step:t1"}],
    }


def _target_delete_plan() -> dict:
    return {
        "kind": "plan",
        "rationale": "删除一个不存在的文件，验证其他不可逆工具仍需审批",
        "tasks": [{"key": "t1", "capability": "fs_delete", "args": {"path": "missing.txt"}, "depends_on": []}],
    }


def _approvals_for(client: TestClient, request_id: str) -> list[dict]:
    events = client.get(f"/requests/{request_id}/events").json()["events"]
    return [event for event in events if event["type"] == EventType.APPROVAL_REQUESTED.value]


def test_code_runner_approval_reused_in_same_session_only(tmp_path: Path) -> None:
    model = ScriptedModel(
        [
            _code_runner_plan(2),
            _code_runner_action(),
            _summary(2),
            _code_runner_plan(3),
            _code_runner_action(),
            _summary(3),
            _code_runner_plan(4),
            _code_runner_plan(5),
        ]
    )
    app = build_pes(tmp_path, model=model, with_mcp=False)
    try:
        client = TestClient(create_app(app))
        first = client.post("/requests", json={"text": "计算 2 的平方", "session_id": "s_grant"}).json()
        assert first["status"] == "waiting_human", first
        assert first["steps"]["t1"]["tool"] == CODE_RUNNER_TOOL
        assert len(_approvals_for(client, first["request_id"])) == 1

        after_approve = client.post(
            f"/requests/{first['request_id']}/decision",
            json={"approval_id": first["approval_id"], "decision": "approve"},
        ).json()
        assert after_approve["status"] == "completed", after_approve

        second = client.post("/requests", json={"text": "计算 3 的平方", "session_id": "s_grant"}).json()
        assert second["status"] == "completed", second
        assert _approvals_for(client, second["request_id"]) == []

        # 新会话没有获得授权：即使工具相同，也必须再次审批。
        other = client.post("/requests", json={"text": "计算 4 的平方", "session_id": "s_other"}).json()
        assert other["status"] == "waiting_human", other
        assert len(_approvals_for(client, other["request_id"])) == 1

        grants = client.get("/api/sessions/s_grant/tool-grants").json()
        assert grants["tools"] == [CODE_RUNNER_TOOL]
        revoked = client.delete(f"/api/sessions/s_grant/tool-grants/{CODE_RUNNER_TOOL}").json()
        assert revoked["revoked"] is True
        after_revoke = client.post("/requests", json={"text": "计算 5 的平方", "session_id": "s_grant"}).json()
        assert after_revoke["status"] == "waiting_human", after_revoke
    finally:
        app.close()


def test_code_runner_grant_does_not_cover_other_irreversible_tools(tmp_path: Path) -> None:
    model = ScriptedModel(
        [_code_runner_plan(2), _code_runner_action(), _summary(2), _target_delete_plan()]
    )
    app = build_pes(tmp_path, model=model, with_mcp=False)
    try:
        client = TestClient(create_app(app))
        first = client.post("/requests", json={"text": "计算 2 的平方", "session_id": "s_grant"}).json()
        assert first["status"] == "waiting_human", first
        done = client.post(
            f"/requests/{first['request_id']}/decision",
            json={"approval_id": first["approval_id"], "decision": "approve"},
        ).json()
        assert done["status"] == "completed", done

        other_tool = client.post("/requests", json={"text": "删除 missing.txt", "session_id": "s_grant"}).json()
        assert other_tool["status"] == "waiting_human", other_tool
        approvals = _approvals_for(client, other_tool["request_id"])
        assert approvals and approvals[-1]["payload"]["tool"] == "fs.delete"
    finally:
        app.close()


def test_rejected_code_runner_approval_does_not_grant_session_access(tmp_path: Path) -> None:
    model = ScriptedModel([_code_runner_plan(2), _code_runner_plan(3)])
    app = build_pes(tmp_path, model=model, with_mcp=False)
    try:
        client = TestClient(create_app(app))
        first = client.post("/requests", json={"text": "计算 2 的平方", "session_id": "s_reject"}).json()
        assert first["status"] == "waiting_human", first
        rejected = client.post(
            f"/requests/{first['request_id']}/decision",
            json={"approval_id": first["approval_id"], "decision": "reject"},
        ).json()
        assert rejected["status"] == "failed", rejected

        second = client.post("/requests", json={"text": "计算 3 的平方", "session_id": "s_reject"}).json()
        assert second["status"] == "waiting_human", second
        assert len(_approvals_for(client, second["request_id"])) == 1
    finally:
        app.close()


def test_session_grant_is_persistent_and_revocable(tmp_path: Path) -> None:
    db = tmp_path / "memory.db"
    state = PesState(db)
    state.grant_session_tool(
        "s_grant", CODE_RUNNER_TOOL, request_id="req_1", approval_id="approval_1"
    )
    state.close()

    reopened = PesState(db)
    try:
        assert reopened.session_tool_grants("s_grant") == frozenset({CODE_RUNNER_TOOL})
        assert reopened.session_tool_grants("s_other") == frozenset()
        assert reopened.revoke_session_tool_grant("s_grant", CODE_RUNNER_TOOL) is True
        assert reopened.session_tool_grants("s_grant") == frozenset()
        assert reopened.revoke_session_tool_grant("s_grant", CODE_RUNNER_TOOL) is False
    finally:
        reopened.close()
