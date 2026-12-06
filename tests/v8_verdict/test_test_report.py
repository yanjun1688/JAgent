"""测试报告读模型：逐条断言为什么过/不过。"""

from __future__ import annotations

import json
from typing import Any

from jagent.test_report import build_report, parse_report, report_refs


def _step_event(artifact_ids: list[str], verdict: str = "failed", summary: str = "0/1 条断言通过") -> dict[str, Any]:
    return {
        "type": "step.finished",
        "seq": 3,
        "payload": {
            "step_id": "step_1",
            "status": "ok",
            "artifact_refs": artifact_ids,
            "observations": {
                "ok": True,
                "plan_id": "plan_x",
                "status_verdict": verdict,
                "summary": summary,
                "test_run_id": "tr_1",
            },
        },
    }


REPORT = {
    "test_run_id": "tr_1",
    "plan_id": "plan_x",
    "env_id": "demo",
    "status": "failed",
    "results": [
        {
            "step_id": "step_1",
            "method": "GET",
            "path": "/api/v1/products",
            "status": 500,
            "error": "",
            "assertions": [
                {
                    "target": "status",
                    "op": "eq",
                    "expected": 200,
                    "actual": 500,
                    "status": "failed",
                    "reason": "期望 200，实际 500",
                }
            ],
        }
    ],
}


def test_report_refs_only_from_steps_with_a_verdict() -> None:
    events = [
        {"type": "step.finished", "payload": {"step_id": "s0", "artifact_refs": ["a" * 64]}},
        _step_event(["b" * 64]),
    ]
    refs = report_refs(events)
    assert [ref.artifact_id for ref in refs] == ["b" * 64]
    assert refs[0].status_verdict == "failed"
    assert refs[0].test_run_id == "tr_1"


def test_parse_report_rejects_non_reports() -> None:
    assert parse_report("not json") is None
    assert parse_report("[]") is None
    assert parse_report(json.dumps({"foo": 1})) is None
    assert parse_report(json.dumps(REPORT)) == REPORT


def test_build_report_returns_per_assertion_evidence() -> None:
    events = [_step_event(["b" * 64])]
    report = build_report(events, lambda artifact_id: json.dumps(REPORT))
    assert report["found"] is True
    assert report["status_verdict"] == "failed"
    assert report["steps"][0]["assertions"][0]["expected"] == 200
    assert report["steps"][0]["assertions"][0]["actual"] == 500


def test_build_report_skips_unreadable_artifacts() -> None:
    events = [_step_event(["b" * 64, "c" * 64])]

    def read(artifact_id: str) -> str:
        if artifact_id == "b" * 64:
            raise FileNotFoundError(artifact_id)
        return json.dumps(REPORT)

    report = build_report(events, read)
    assert report["found"] is True
    assert report["artifact_id"] == "c" * 64


def test_no_report_is_found_false_not_a_pass() -> None:
    report = build_report([], lambda artifact_id: "")
    assert report["found"] is False
    assert "没有" in report["reason"]
