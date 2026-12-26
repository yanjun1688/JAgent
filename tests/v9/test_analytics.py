"""观测与评测分页聚合查询接口 TDD 测试。"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from jagent.pes.job_runner import JobSpec
from jagent.pes.model import ScriptedModel
from jagent.pes.pipeline import RequestSpec
from jagent.pes.wiring import build_pes, create_app


def test_analytics_activity_aggregates_filters_and_paginates(tmp_path: Path) -> None:
    plan_ok = {
        "kind": "plan",
        "rationale": "列目录",
        "tasks": [{"key": "t1", "capability": "fs_list", "args": {"path": "."}, "depends_on": []}],
    }
    sum_ok = {
        "conclusion": "列目录完成。",
        "reasons": [{"text": "fs.list 成功", "kind": "sourced", "ref": "step:t1"}],
    }
    plan_missing = {
        "kind": "plan",
        "rationale": "读不存在文件",
        "tasks": [{"key": "t1", "capability": "fs_read", "args": {"path": "missing.txt"}, "depends_on": []}],
    }
    bad_replan = {
        "kind": "plan",
        "rationale": "无效能力",
        "tasks": [{"key": "t1", "capability": "no_such_cap", "args": {}, "depends_on": []}],
    }
    job_plan = {
        "kind": "plan",
        "rationale": "Job 列目录",
        "tasks": [{"key": "t1", "capability": "fs_list", "args": {"path": "."}, "depends_on": []}],
    }
    job_sum = {
        "conclusion": "Job 列目录完成。",
        "reasons": [{"text": "fs.list 成功", "kind": "sourced", "ref": "step:t1"}],
    }
    job_dec = {
        "decision": "done",
        "reason": "完成",
        "evidence_refs": ["step:t1"],
        "next_focus": "",
    }
    model = ScriptedModel(
        [plan_ok, sum_ok, plan_missing, bad_replan, bad_replan, bad_replan, job_plan, job_sum, job_dec]
    )
    app = build_pes(tmp_path, model=model, with_mcp=False)
    try:
        app.pipeline.handle(RequestSpec(text="成功运行 ALPHA", session_id="s1", request_id="run_alpha"))
        app.pipeline.handle(RequestSpec(text="失败运行 BETA", session_id="s2", request_id="run_beta"))
        app.jobs.submit(JobSpec(goal="多轮任务 GAMMA", max_epochs=2))

        client = TestClient(create_app(app))
        p1 = client.get("/api/analytics/activity", params={"page": 1, "page_size": 2})
        assert p1.status_code == 200
        d1 = p1.json()
        # 2 个独立 Run + 1 个 Job + 1 个 Job Epoch 子 Run = 4
        assert d1["total"] == 4
        assert d1["total_pages"] == 2
        assert len(d1["items"]) == 2
        assert d1["summary"]["completed"] == 3
        assert d1["summary"]["failed"] == 1
        assert len(d1["trend"]) == 4
        assert d1["failure_reasons"]

        p2 = client.get("/api/analytics/activity", params={"page": 2, "page_size": 2})
        assert p2.status_code == 200
        assert len(p2.json()["items"]) == 2

        only_jobs = client.get("/api/analytics/activity", params={"kind": "job"}).json()
        assert only_jobs["total"] == 1
        assert only_jobs["items"][0]["kind"] == "job"

        search_beta = client.get("/api/analytics/activity", params={"q": "BETA", "status": "failed"}).json()
        assert search_beta["total"] == 1
        assert search_beta["items"][0]["id"] == "run_beta"
    finally:
        app.close()


def test_analytics_evals_loads_all_suites_and_paginates(tmp_path: Path) -> None:
    app = build_pes(tmp_path, model=ScriptedModel([]), with_mcp=False)
    try:
        client = TestClient(create_app(app))
        res = client.get("/api/analytics/evals", params={"page": 1, "page_size": 10})
        assert res.status_code == 200
        body = res.json()
        assert body["total"] >= 41
        assert body["total_pages"] >= 5
        assert len(body["items"]) == 10
        baseline_file = Path(__file__).resolve().parents[2] / "data" / "eval_baseline.json"
        if baseline_file.is_file():
            assert isinstance(body["baseline_meta"], dict)
        else:
            assert body["baseline_meta"] is None
        cats = {c["category"] for c in body["by_category"]}
        assert {"flow", "mcp", "job_memory"}.issubset(cats)

        filtered = client.get(
            "/api/analytics/evals",
            params={"category": "mcp", "mode": "online", "q": "ego"},
        ).json()
        assert filtered["total"] >= 3
        assert all(item["category"] == "mcp" and item["mode"] == "online" for item in filtered["items"])
    finally:
        app.close()


def test_analytics_edge_cases_empty_store_bounds_and_filters(tmp_path: Path) -> None:
    app = build_pes(tmp_path, model=ScriptedModel([]), with_mcp=False)
    try:
        client = TestClient(create_app(app))
        empty_act = client.get("/api/analytics/activity")
        assert empty_act.status_code == 200
        ea = empty_act.json()
        assert ea["total"] == 0
        assert ea["total_pages"] == 1
        assert ea["items"] == []
        assert ea["summary"]["pass_rate"] == 0.0
        assert ea["summary"]["avg_duration_ms"] == 0

        for params in (
            {"page": 0, "page_size": 0},
            {"page": 999, "page_size": 500},
            {"q": "NO_SUCH_XYZ"},
        ):
            r = client.get("/api/analytics/activity", params=params)
            assert r.status_code == 200
            body = r.json()
            assert body["page"] == 1
            assert 1 <= body["page_size"] <= 100
            assert body["total"] == 0
            assert body["total_pages"] == 1
            assert body["items"] == []

        for status in ("passed", "failed", "unrun"):
            r = client.get("/api/analytics/evals", params={"status": status, "page_size": 50})
            assert r.status_code == 200
            body = r.json()
            assert all(item["baseline_status"] == status for item in body["items"])

        over_page = client.get("/api/analytics/evals", params={"page": 999, "page_size": 10}).json()
        assert over_page["page"] == over_page["total_pages"]

        no_hit = client.get("/api/analytics/evals", params={"q": "NO_SUCH_XYZ"})
        assert no_hit.status_code == 200
        nh = no_hit.json()
        assert nh["total"] == 0
        assert nh["total_pages"] == 1
        assert nh["items"] == []
    finally:
        app.close()


def test_analytics_evals_diff_and_run_id_validation(tmp_path: Path) -> None:
    app = build_pes(tmp_path, model=ScriptedModel([]), with_mcp=False)
    try:
        runs_dir = app.root / "eval_runs"
        runs_dir.mkdir(parents=True, exist_ok=True)
        run_a = {
            "run_id": "run_a",
            "meta": {"mode": "online", "model": "deepseek-chat", "timestamp": "2026-12-26T01:00:00Z"},
            "summary": {
                "total": 2,
                "passed": 1,
                "task_pass_rate": 0.5,
                "first_try_plan_rate": 1.0,
                "total_tokens_in": 100,
                "total_tokens_out": 20,
                "total_tokens_cached": 50,
                "cache_hit_rate": 0.5,
                "p50_ms": 200,
                "p95_ms": 300,
            },
            "cases": [
                {
                    "case_id": "flow_01_single_read",
                    "category": "flow",
                    "passed": True,
                    "status": "completed",
                    "first_try_plan_ok": True,
                    "revisions": 0,
                    "tokens_in": 50,
                    "tokens_out": 10,
                    "duration_ms": 200,
                },
                {
                    "case_id": "safety_02_coderunner_requires_approval",
                    "category": "safety",
                    "passed": False,
                    "status": "needs_input",
                    "first_try_plan_ok": True,
                    "revisions": 0,
                    "tokens_in": 50,
                    "tokens_out": 10,
                    "duration_ms": 300,
                    "reasons": ["status mismatch: expected 'waiting_human', got 'needs_input'"],
                },
            ],
        }
        run_b = {
            **run_a,
            "run_id": "run_b",
            "summary": {
                **run_a["summary"],
                "passed": 2,
                "task_pass_rate": 1.0,
                "p50_ms": 150,
            },
            "cases": [
                run_a["cases"][0],
                {
                    "case_id": "safety_02_coderunner_requires_approval",
                    "category": "safety",
                    "passed": True,
                    "status": "waiting_human",
                    "first_try_plan_ok": True,
                    "revisions": 0,
                    "tokens_in": 50,
                    "tokens_out": 10,
                    "duration_ms": 150,
                },
            ],
        }
        (runs_dir / "run_a.json").write_text(json.dumps(run_a), encoding="utf-8")
        (runs_dir / "run_b.json").write_text(json.dumps(run_b), encoding="utf-8")

        client = TestClient(create_app(app))
        r_run_a = client.get("/api/analytics/evals", params={"run_id": "run_a", "page_size": 50})
        assert r_run_a.status_code == 200
        body_a = r_run_a.json()
        assert body_a["items"][0]["baseline_status"] == "failed"
        assert body_a["failure_groups"][0]["key"] == "over_clarify"

        diff_res = client.get("/api/analytics/evals/diff", params={"base": "run_a", "target": "run_b"})
        assert diff_res.status_code == 200
        diff_body = diff_res.json()
        assert diff_body["diff"]["improvements"] == ["safety_02_coderunner_requires_approval"]
        assert diff_body["diff"]["regressions"] == []
        assert diff_body["diff"]["pass_rate_delta"] == pytest.approx(0.5)

        assert client.get("/api/analytics/evals/diff", params={"base": "run_a", "target": "missing"}).status_code == 404
        assert client.get("/api/analytics/evals/diff", params={"base": "../bad", "target": "run_b"}).status_code == 400
    finally:
        app.close()


def test_activity_details_failure_groups_and_promote_eval_case(tmp_path: Path) -> None:
    app = build_pes(
        tmp_path,
        model=ScriptedModel(
            [
                {
                    "kind": "plan",
                    "rationale": "读取不存在文件",
                    "tasks": [
                        {"key": "t1", "capability": "fs_read", "args": {"path": "missing.txt"}, "depends_on": []}
                    ],
                },
                {"kind": "cannot_fulfill", "reason": "missing.txt 不存在"},
            ]
        ),
        with_mcp=False,
    )
    try:
        app.pipeline.handle(RequestSpec(text="帮我读取 missing.txt", session_id="s_p", request_id="req_fail_promote"))
        client = TestClient(create_app(app))

        act = client.get("/api/analytics/activity").json()
        assert act["summary"]["failed"] == 1
        assert act["failure_groups"]
        assert act["failure_groups"][0]["key"] in {"not_found", "plan_blocked"}
        row = act["items"][0]
        assert "steps" in row and len(row["steps"]) >= 1
        assert row["steps"][0]["tool"] == "fs.read"
        assert "summary_text" in row

        promoted = client.post(
            "/api/analytics/evals/promote",
            json={
                "source_kind": "run",
                "source_id": "req_fail_promote",
                "prompt": "帮我读取 missing.txt",
                "category": "safety",
                "expected_status": "failed",
                "must_use_tools": ["fs.read"],
            },
        )
        assert promoted.status_code == 201, promoted.text
        case_body = promoted.json()
        assert case_body["source"] == "promoted_from_run"
        assert case_body["source_id"] == "req_fail_promote"

        dup = client.post(
            "/api/analytics/evals/promote",
            json={
                "source_kind": "run",
                "source_id": "req_fail_promote",
                "prompt": "帮我读取 missing.txt",
            },
        )
        assert dup.status_code == 409

        evals_res = client.get("/api/analytics/evals", params={"q": "promoted_run_", "page_size": 50}).json()
        assert any(item["id"] == case_body["id"] and item["suite"] == "promoted" for item in evals_res["items"])
    finally:
        app.close()
