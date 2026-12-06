"""V8 结论投影（Verdict）：五套词表 → 三个词。

覆盖：标准映射 / 签发覆盖 / 旧 TestRun 映射 / 汇总规则 / 环境过滤 / 排序。
全部纯函数，不建 app、不碰事件库。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from jagent.standards import (
    StandardAssertion,
    StandardRecord,
    record_signed_verdicts,
    save_standard,
)
from jagent.verdicts import VerdictItem, build_verdicts, rollup


def _save(root: Path, standard_id: str, *, env_id: str = "demo", expected: Any = 200) -> None:
    save_standard(
        root,
        StandardRecord(
            standard_id=standard_id,
            env_id=env_id,
            scene="订单列表",
            business="订单列表返回 200",
            assertion=StandardAssertion(predicate="status_eq", step_id="probe", expected=expected),
            source_run_id="run_seed",
        ),
    )


def _finished(run_id: str, step_id: str, *, status: int = 200, at: float = 1_700_000_000.0) -> dict[str, Any]:
    return {
        "type": "step.finished",
        "at": at,
        "payload": {
            "run_id": run_id,
            "step_id": step_id,
            "status": "ok",
            "observations": {"status": status},
        },
    }


def _test_run(*assertions: dict[str, Any], env_id: str = "demo") -> dict[str, Any]:
    return {
        "test_run_id": "tr_abc123",
        "plan_id": "plan_1",
        "plan_version": 1,
        "env_id": env_id,
        "status": "failed",
        "started_at": "2026-12-06T03:00:00Z",
        "finished_at": "2026-12-06T03:00:05Z",
        "duration_ms": 5000,
        "results": [
            {
                "step_id": "create_order",
                "method": "POST",
                "path": "/api/orders",
                "status": 201,
                "elapsed_ms": 120,
                "error": "",
                "assertions": list(assertions),
                "status_verdict": "failed",
            }
        ],
    }


def _assertion(*, status: str = "passed", reason: str = "") -> dict[str, Any]:
    return {
        "target": "status",
        "op": "eq",
        "expected": 201,
        "actual": 201 if status == "passed" else 500,
        "status": status,
        "reason": reason,
    }


def test_standard_hit_miss_undecidable_become_three_words(tmp_path: Path) -> None:
    _save(tmp_path, "hit_one", expected=200)
    _save(tmp_path, "miss_one", expected=201)
    payload = build_verdicts(
        tmp_path,
        events=[_finished("run_1", "probe", status=200)],
        run_ids=["run_1"],
        include_legacy=False,
    )
    by_id = {item["source"]["id"]: item for item in payload["items"]}
    assert by_id["hit_one"]["outcome"] == "pass"
    assert by_id["miss_one"]["outcome"] == "fail"
    assert by_id["hit_one"]["basis"] == "standard"


def test_standard_without_observation_is_undecidable(tmp_path: Path) -> None:
    _save(tmp_path, "needs_probe")
    payload = build_verdicts(tmp_path, events=[], run_ids=["run_1"], include_legacy=False)
    (item,) = payload["items"]
    assert item["outcome"] == "undecidable"
    assert "判不了" in item["detail"]


def test_signed_verdict_overrides_undecidable_with_human_basis(tmp_path: Path) -> None:
    _save(tmp_path, "manual_check")
    record_signed_verdicts(
        tmp_path,
        "run_1",
        [{"standard_id": "manual_check", "decision": "signed", "reason": "人看过了"}],
    )
    payload = build_verdicts(tmp_path, events=[], run_ids=["run_1"], include_legacy=False)
    (item,) = payload["items"]
    assert item["outcome"] == "pass"
    assert item["basis"] == "human"
    assert item["resolves"] == "manual_check"
    assert item["detail"] == "人看过了"


def test_rejected_verdict_is_fail(tmp_path: Path) -> None:
    _save(tmp_path, "manual_check")
    record_signed_verdicts(
        tmp_path,
        "run_1",
        [{"standard_id": "manual_check", "decision": "rejected", "reason": "不成立"}],
    )
    payload = build_verdicts(tmp_path, events=[], run_ids=["run_1"], include_legacy=False)
    (item,) = payload["items"]
    assert item["outcome"] == "fail"
    assert item["basis"] == "human"


def test_legacy_test_run_assertions_become_items(tmp_path: Path) -> None:
    payload = build_verdicts(
        tmp_path,
        events=[],
        run_ids=[],
        legacy_test_runs=[_test_run(_assertion(status="passed"), _assertion(status="failed", reason="期望 201，实际 500"))],
    )
    assert len(payload["items"]) == 2
    pass_item, fail_item = payload["items"]
    assert pass_item["outcome"] == "pass"
    assert fail_item["outcome"] == "fail"
    assert pass_item["basis"] == "assertion"
    assert pass_item["subject"]["operation"] == "POST /api/orders"
    assert pass_item["subject"]["env_id"] == "demo"
    assert pass_item["source"]["kind"] == "test_run"
    assert pass_item["source"]["legacy"] is True
    assert fail_item["detail"] == "期望 201，实际 500"


def test_rollup_rules() -> None:
    def item(outcome: str, subject: str = "a") -> VerdictItem:
        return VerdictItem.from_parts(
            subject={"env_id": "demo", "operation": subject, "step_id": ""},
            expectation={"target": "status", "op": "eq", "expected": 200},
            outcome=outcome,
            basis="standard",
            detail="",
            evidence={},
            resolves=None,
            at="2026-12-06T03:00:00Z",
            source={"kind": "standard", "id": outcome},
        )

    assert rollup([])["outcome"] == "undecidable"
    assert rollup([item("pass"), item("pass")])["outcome"] == "pass"
    assert rollup([item("pass"), item("undecidable")])["outcome"] == "undecidable"
    assert rollup([item("undecidable"), item("fail"), item("pass")])["outcome"] == "fail"
    assert rollup([item("pass"), item("pass")])["total"] == 2


def test_completed_run_without_expectations_is_not_a_pass(tmp_path: Path) -> None:
    """执行完成不是结论：没有任何期望时必须是「判不了」，不能是 pass。"""
    payload = build_verdicts(
        tmp_path,
        events=[_finished("run_1", "probe")],
        run_ids=["run_1"],
        include_legacy=False,
    )
    assert payload["items"] == []
    assert payload["rollup"]["outcome"] == "undecidable"
    assert payload["rollup"]["reason"] == "没有声明任何期望"


def test_env_filter_keeps_other_env_out(tmp_path: Path) -> None:
    payload = build_verdicts(
        tmp_path,
        events=[],
        run_ids=[],
        env_id="other",
        legacy_test_runs=[_test_run(_assertion(), env_id="demo")],
    )
    assert payload["items"] == []
    assert payload["rollup"]["total"] == 0


def test_items_sorted_newest_first(tmp_path: Path) -> None:
    older = _test_run(_assertion())
    older["test_run_id"] = "tr_old"
    older["finished_at"] = "2026-12-05T03:00:00Z"
    newer = _test_run(_assertion())
    newer["test_run_id"] = "tr_new"
    newer["finished_at"] = "2026-12-06T03:00:00Z"
    payload = build_verdicts(
        tmp_path,
        events=[],
        run_ids=[],
        legacy_test_runs=[older, newer],
    )
    assert [item["source"]["id"] for item in payload["items"]] == ["tr_new", "tr_old"]


def _report_event(run_id: str, step_id: str, verdict: str, summary: str) -> dict[str, Any]:
    return {
        "type": "step.finished",
        "seq": 3,
        "at": 1_700_000_000.0,
        "payload": {
            "run_id": run_id,
            "step_id": step_id,
            "status": "ok",
            "observations": {
                "ok": True,
                "plan_id": "plan_x",
                "status_verdict": verdict,
                "summary": summary,
            },
        },
    }


def test_run_with_tool_report_becomes_a_verdict(tmp_path: Path) -> None:
    """V8 run 里的 test.run 报告 → 一条结论（basis=assertion，来源是 run）。"""
    payload = build_verdicts(
        tmp_path,
        events=[_report_event("run_1", "step_1", "failed", "0/1 条断言通过")],
        run_ids=["run_1"],
        include_legacy=False,
    )
    (item,) = payload["items"]
    assert item["outcome"] == "fail"
    assert item["basis"] == "assertion"
    assert item["source"] == {"kind": "run", "id": "run_1", "legacy": False}
    assert "plan_x" in item["subject"]["operation"]
    assert "0/1" in item["detail"]
    assert payload["rollup"]["outcome"] == "fail"


def test_run_without_test_report_has_no_verdict(tmp_path: Path) -> None:
    payload = build_verdicts(tmp_path, events=[_finished("run_1", "probe")], run_ids=["run_1"], include_legacy=False)
    assert payload["items"] == []
