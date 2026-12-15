"""E1 Wave 2 TDD：通用只读 explore (paradigm="bounded") 接入 PES 主编排链路测试。"""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

from fastapi.testclient import TestClient

from jagent.pes.contracts import EventType
from jagent.pes.model import ScriptedModel
from jagent.pes.planning import check_draft
from jagent.pes.subagents.bounded import EXPLORE_CAPABILITY, EXPLORE_TOOL
from jagent.pes.subagents.coderunner import CODE_RUNNER_TOOL
from jagent.pes.types import CommitmentPolicy, PlanDraft, TaskDraft
from jagent.pes.wiring import build_pes, create_app


def test_catalog_exposes_explore_once_as_bounded_paradigm(tmp_path: Path) -> None:
    app = build_pes(tmp_path, with_mcp=False)
    try:
        cap = app.catalog.maybe(EXPLORE_CAPABILITY)
        assert cap is not None
        assert cap.paradigm == "bounded"
        assert cap.side_effect == "none"
        assert cap.tools == (EXPLORE_TOOL,)
        assert cap.max_iterations >= 1
        assert app.catalog.maybe("bounded_explore") is None

        reloaded = app.reload()
        reloaded_cap = reloaded.maybe(EXPLORE_CAPABILITY)
        assert reloaded_cap is not None
        assert reloaded_cap.paradigm == "bounded"
        assert reloaded.maybe("bounded_explore") is None
    finally:
        app.close()


def test_check_draft_rejects_bounded_with_invalid_max_iterations() -> None:
    class _BadBoundedCatalog:
        def canonical_name(self, name: str) -> str:
            return name

        def maybe(self, name: str) -> object:
            return SimpleNamespace(
                name=name,
                paradigm="bounded",
                max_iterations=0,
                input_schema={"type": "object", "properties": {"goal": {"type": "string"}}, "required": ["goal"]},
            )

    draft = PlanDraft(tasks=(TaskDraft(key="t1", capability="explore", args={"goal": "查线索"}),), rationale="bad")
    issues = check_draft(draft, _BadBoundedCatalog(), max_steps=8)  # type: ignore[arg-type]
    assert issues and issues[0]["code"] == "invalid_bounded_budget", issues


def test_pes_e2e_explore_then_coderunner_then_summarize(tmp_path: Path) -> None:
    plan = {
        "kind": "plan",
        "rationale": "先写入线索文件，再用 explore 动态发现并读取，最后交给 code_runner 求和",
        "tasks": [
            {
                "key": "t1",
                "capability": "fs_write",
                "args": {"path": "clue.txt", "content": "10,20,30"},
                "depends_on": [],
            },
            {
                "key": "t2",
                "capability": "explore",
                "args": {"goal": "查找 notes 目录下的数字线索", "namespaces": ["local"]},
                "depends_on": ["t1"],
            },
            {
                "key": "t3",
                "capability": "code_runner",
                "args": {"goal": "计算 csv 总和", "inputs": {"csv": "{{t2.data.csv}}"}},
                "depends_on": ["t2"],
            },
        ],
    }
    explore_turn_1 = {"action": "call", "calls": [{"tool": "fs.list", "args": {"path": "."}}]}
    explore_turn_2 = {"action": "call", "calls": [{"tool": "fs.read", "args": {"path": "clue.txt"}}]}
    explore_turn_3 = {
        "action": "conclude",
        "answer": "找到 notes/a.txt 内容为 10,20,30。",
        "findings": {"csv": "10,20,30"},
        "gaps": [],
    }
    coderunner_action = {
        "action": "run",
        "script_path": "calc.py",
        "code": (
            "import json\n"
            "from pathlib import Path\n"
            "raw = json.loads(Path('inputs/inputs.json').read_text(encoding='utf-8'))['csv']\n"
            "total = sum(int(x) for x in raw.split(','))\n"
            "Path('outputs').mkdir(exist_ok=True)\n"
            "Path('outputs/result.json').write_text(json.dumps({'sum': total}), encoding='utf-8')\n"
        ),
        "final": True,
        "answer": "总和为 60。",
    }
    summary = {
        "conclusion": "explore 定位线索后由 code_runner 计算得到总和 60。",
        "reasons": [
            {"text": "explore 只读探索找到 notes/a.txt", "kind": "sourced", "ref": "step:t2"},
            {"text": "code_runner 计算 sum=60", "kind": "sourced", "ref": "step:t3"},
        ],
    }

    app = build_pes(
        tmp_path,
        model=ScriptedModel([plan, explore_turn_1, explore_turn_2, explore_turn_3, coderunner_action, summary]),
        with_mcp=False,
    )
    try:
        client = TestClient(create_app(app))
        created = client.post("/requests", json={"text": "探索 notes 并计算总和", "session_id": "s_bnd1"}).json()
        request_id = created["request_id"]

        # t2 explore 只读免审批直接通过，到 t3 code_runner 才挂起
        assert created["status"] == "waiting_human", created
        assert [a["step_id"] for a in created["approvals"]] == ["t3"]
        assert created["steps"]["t2"]["tool"] == EXPLORE_TOOL
        assert created["steps"]["t2"]["status"] == "passed"
        assert created["steps"]["t3"]["tool"] == CODE_RUNNER_TOOL

        done = client.post(
            f"/requests/{request_id}/decision",
            json={"approval_id": created["approval_id"], "decision": "approve"},
        ).json()
        assert done["status"] == "completed", done
        assert done["models_by_stage"].get("executing", 0) == 0
        assert done["steps"]["t3"]["observations"]["data"] == {"sum": 60}

        explore_journal_id = done["steps"]["t2"]["observations"]["journal_artifact_id"]
        journal_resp = client.get(f"/requests/{request_id}/artifacts/{explore_journal_id}")
        assert journal_resp.status_code == 200
        assert journal_resp.headers["content-type"].startswith("application/x-ndjson")
        assert json.loads(journal_resp.text.splitlines()[0])["kind"] == "task_started"
    finally:
        app.close()


def test_pes_e2e_explore_budget_exhaustion_fails_cleanly_with_journal(tmp_path: Path) -> None:
    plan = {
        "kind": "plan",
        "rationale": "执行必将超轮次上限的 explore",
        "tasks": [{"key": "t1", "capability": "explore", "args": {"goal": "无限探索"}, "depends_on": []}],
    }
    bad_turns = ["not json" for _ in range(10)]
    app = build_pes(
        tmp_path,
        model=ScriptedModel([plan, *bad_turns]),
        with_mcp=False,
        policy=CommitmentPolicy(max_revisions=0),
    )
    try:
        client = TestClient(create_app(app))
        created = client.post("/requests", json={"text": "探索超限", "session_id": "s_bnd2"}).json()
        assert created["status"] == "failed", created
        request_id = created["request_id"]

        events = app.store.read(run_id=request_id)
        event_types = [e.type for e in events]
        assert EventType.FAILURE_CLASSIFIED in event_types
        assert EventType.COMMITMENT_DECIDED in event_types

        journal_id = created["steps"]["t1"]["observations"]["journal_artifact_id"]
        journal_resp = client.get(f"/requests/{request_id}/artifacts/{journal_id}")
        assert journal_resp.status_code == 200
        assert "budget_exhausted" in journal_resp.text
    finally:
        app.close()
