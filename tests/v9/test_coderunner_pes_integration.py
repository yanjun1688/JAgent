"""Wave 3 TDD：CodeRunner 接入 PES 主编排链路集成测试（正反向用例）。"""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path

from fastapi.testclient import TestClient

from jagent.pes.config import load_config
from jagent.pes.contracts import EventType, Step
from jagent.pes.model import ScriptedModel
from jagent.pes.reference_check import check_references
from jagent.pes.subagents.coderunner import (
    CODE_RUNNER_CAPABILITY,
    CODE_RUNNER_TOOL,
    coderunner_tool_spec,
)
from jagent.pes.types import CommitmentPolicy, FrozenPlan
from jagent.pes.wiring import build_pes, create_app


def _frozen(*steps: Step) -> FrozenPlan:
    return FrozenPlan(
        draft=None,  # type: ignore[arg-type]
        steps=steps,
        capability_snapshot={},
        tool_snapshot=(),
        tool_snapshot_hash="",
        version=1,
        digest="",
        frozen_at=0.0,
    )


def test_catalog_exposes_code_runner_once_as_agent_paradigm(tmp_path: Path) -> None:
    app = build_pes(tmp_path, with_mcp=False)
    try:
        cap = app.catalog.maybe(CODE_RUNNER_CAPABILITY)
        assert cap is not None
        assert cap.paradigm == "agent"
        assert cap.side_effect == "irreversible"
        assert cap.tools == (CODE_RUNNER_TOOL,)
        assert app.catalog.maybe("subagent_code_runner") is None

        reloaded = app.reload()
        reloaded_cap = reloaded.maybe(CODE_RUNNER_CAPABILITY)
        assert reloaded_cap is not None
        assert reloaded_cap.paradigm == "agent"
        assert reloaded.maybe("subagent_code_runner") is None
    finally:
        app.close()


def test_reference_check_allows_nested_scalar_in_inputs_and_rejects_whole_scalar() -> None:
    fs_read_schema = {
        "type": "object",
        "properties": {"ok": {"type": "boolean"}, "content": {"type": "string"}},
    }
    search_schema = {
        "type": "object",
        "properties": {"ok": {"type": "boolean"}, "data": {"type": "object"}},
    }
    specs = {CODE_RUNNER_TOOL: coderunner_tool_spec()}

    nested_plan = _frozen(
        Step(id="t1", tool="fs.read"),
        Step(
            id="t2",
            tool=CODE_RUNNER_TOOL,
            args={"goal": "计算", "inputs": {"csv": "{{t1.content}}"}},
            depends_on=("t1",),
        ),
    )
    assert check_references(nested_plan, {"fs.read": fs_read_schema}, specs) == []

    whole_object_plan = _frozen(
        Step(id="t1", tool="meta.search"),
        Step(
            id="t2",
            tool=CODE_RUNNER_TOOL,
            args={"goal": "计算", "inputs": "{{t1.data}}"},
            depends_on=("t1",),
        ),
    )
    assert check_references(whole_object_plan, {"meta.search": search_schema}, specs) == []

    whole_scalar_plan = _frozen(
        Step(id="t1", tool="fs.read"),
        Step(
            id="t2",
            tool=CODE_RUNNER_TOOL,
            args={"goal": "计算", "inputs": "{{t1.content}}"},
            depends_on=("t1",),
        ),
    )
    issues = check_references(whole_scalar_plan, {"fs.read": fs_read_schema}, specs)
    assert issues and "需要 object" in issues[0], issues


def test_pes_e2e_upstream_binding_approval_execution_artifacts_and_summary(tmp_path: Path) -> None:
    plan = {
        "kind": "plan",
        "rationale": "写入数字文件，读取后用 CodeRunner 计算总和并输出 Markdown 报告",
        "tasks": [
            {
                "key": "t1",
                "capability": "fs_write",
                "args": {"path": "numbers.txt", "content": "10,20,30"},
                "depends_on": [],
            },
            {
                "key": "t2",
                "capability": "fs_read",
                "args": {"path": "numbers.txt"},
                "depends_on": ["t1"],
            },
            {
                "key": "t3",
                "capability": "code_runner",
                "args": {"goal": "解析 csv 并生成总和与报告", "inputs": {"csv": "{{t2.content}}"}},
                "depends_on": ["t2"],
            },
        ],
    }
    coderunner_action = {
        "action": "run",
        "script_path": "sum_csv.py",
        "code": (
            "import json\n"
            "from pathlib import Path\n"
            "raw = json.loads(Path('inputs/inputs.json').read_text(encoding='utf-8'))['csv']\n"
            "nums = [int(x) for x in raw.split(',') if x.strip()]\n"
            "total = sum(nums)\n"
            "Path('outputs').mkdir(exist_ok=True)\n"
            "Path('outputs/result.json').write_text(json.dumps({'sum': total, 'count': len(nums)}), encoding='utf-8')\n"
            "Path('outputs/report.md').write_text(f'# Sum\\n{total}\\n', encoding='utf-8', newline='\\n')\n"
        ),
        "final": True,
        "answer": "总和为 60，共 3 个数字。",
    }
    summary = {
        "conclusion": "已完成 CSV 求和计算，总和为 60。",
        "reasons": [{"text": "CodeRunner 计算得到 sum=60", "kind": "sourced", "ref": "step:t3"}],
    }

    app = build_pes(tmp_path, model=ScriptedModel([plan, coderunner_action, summary]), with_mcp=False)
    try:
        client = TestClient(create_app(app))
        created = client.post("/requests", json={"text": "统计 numbers.txt 总和", "session_id": "s_cr1"}).json()
        request_id = created["request_id"]

        assert created["status"] == "waiting_human", created
        assert [a["step_id"] for a in created["approvals"]] == ["t3"]
        assert created["steps"]["t3"]["tool"] == CODE_RUNNER_TOOL

        approval_id = created["approval_id"]
        done = client.post(
            f"/requests/{request_id}/decision",
            json={"approval_id": approval_id, "decision": "approve"},
        ).json()
        assert done["status"] == "completed", done

        final = client.get(f"/requests/{request_id}").json()
        assert final["models_by_stage"].get("executing", 0) == 0
        assert final["writebacks"], final

        obs = final["steps"]["t3"]["observations"]
        assert obs["data"] == {"sum": 60, "count": 3}
        report_id = obs["output_files"]["outputs/report.md"]
        journal_id = obs["journal_artifact_id"]

        report_resp = client.get(f"/requests/{request_id}/artifacts/{report_id}")
        assert report_resp.status_code == 200
        assert report_resp.headers["content-type"].startswith("text/markdown")
        assert report_resp.text == "# Sum\n60\n"

        journal_resp = client.get(f"/requests/{request_id}/artifacts/{journal_id}")
        assert journal_resp.status_code == 200
        assert journal_resp.headers["content-type"].startswith("application/x-ndjson")
        assert "task_started" in journal_resp.text

        assert client.get(f"/requests/req_other/artifacts/{report_id}").status_code == 404
        assert any("t3" in str(seq) for seq in final["summary"]["evidence_seqs"])
    finally:
        app.close()


def test_pes_e2e_downstream_step_binds_coderunner_structured_data(tmp_path: Path) -> None:
    cfg = load_config()
    cfg = replace(cfg, budget=replace(cfg.budget, auto_approve_tools=(CODE_RUNNER_TOOL,)))
    plan = {
        "kind": "plan",
        "rationale": "先用 CodeRunner 计算，再把结构化结论写入工作区文件",
        "tasks": [
            {
                "key": "t1",
                "capability": "code_runner",
                "args": {"goal": "生成 headline", "inputs": {"value": 99}},
                "depends_on": [],
            },
            {
                "key": "t2",
                "capability": "fs_write",
                "args": {"path": "summary.txt", "content": "{{t1.data.headline}}"},
                "depends_on": ["t1"],
            },
        ],
    }
    coderunner_action = {
        "action": "run",
        "script_path": "headline.py",
        "code": (
            "import json\n"
            "from pathlib import Path\n"
            "val = json.loads(Path('inputs/inputs.json').read_text(encoding='utf-8'))['value']\n"
            "Path('outputs').mkdir(exist_ok=True)\n"
            "Path('outputs/result.json').write_text(json.dumps({'headline': f'SUM={val}'}), encoding='utf-8')\n"
        ),
        "final": True,
        "answer": "SUM=99",
    }
    summary = {
        "conclusion": "已生成并落盘 SUM=99。",
        "reasons": [{"text": "写入 summary.txt 通过读回校验", "kind": "sourced", "ref": "step:t2"}],
    }

    app = build_pes(tmp_path, config=cfg, model=ScriptedModel([plan, coderunner_action, summary]), with_mcp=False)
    try:
        client = TestClient(create_app(app))
        created = client.post("/requests", json={"text": "生成 headline 并写入", "session_id": "s_cr2"}).json()
        assert created["status"] == "completed", created
        request_id = created["request_id"]
        written = (tmp_path / "ws" / request_id / "summary.txt").read_text(encoding="utf-8")
        assert written == "SUM=99"
    finally:
        app.close()


def test_pes_e2e_coderunner_budget_exhaustion_fails_cleanly_with_journal_artifact(tmp_path: Path) -> None:
    cfg = load_config()
    cfg = replace(cfg, budget=replace(cfg.budget, auto_approve_tools=(CODE_RUNNER_TOOL,)))
    plan = {
        "kind": "plan",
        "rationale": "执行必将超预算的 CodeRunner 任务",
        "tasks": [
            {
                "key": "t1",
                "capability": "code_runner",
                "args": {"goal": "反复失败直至达到轮次上限"},
                "depends_on": [],
            }
        ],
    }
    # 10 轮均不返回合法 action，触发默认 max_turns=10 预算耗尽 -> UNRESOLVED
    bad_turns = ["not json" for _ in range(12)]
    app = build_pes(
        tmp_path,
        config=cfg,
        model=ScriptedModel([plan, *bad_turns]),
        with_mcp=False,
        policy=CommitmentPolicy(max_revisions=0),
    )
    try:
        client = TestClient(create_app(app))
        created = client.post("/requests", json={"text": "执行超限任务", "session_id": "s_cr3"}).json()
        assert created["status"] == "failed", created
        request_id = created["request_id"]

        events = app.store.read(run_id=request_id)
        event_types = [e.type for e in events]
        assert EventType.FAILURE_CLASSIFIED in event_types
        assert EventType.COMMITMENT_DECIDED in event_types
        assert EventType.ARTIFACT_WRITTEN in event_types

        journal_id = created["steps"]["t1"]["observations"]["journal_artifact_id"]
        assert journal_id
        journal_resp = client.get(f"/requests/{request_id}/artifacts/{journal_id}")
        assert journal_resp.status_code == 200
        assert "budget_exhausted" in journal_resp.text
        # 验证产物事件确已登记该 journal_id
        artifact_ids = [
            e.payload.get("artifact_id") for e in events if e.type is EventType.ARTIFACT_WRITTEN
        ]
        assert journal_id in artifact_ids
        assert json.loads(journal_resp.text.splitlines()[0])["kind"] == "task_started"
    finally:
        app.close()
