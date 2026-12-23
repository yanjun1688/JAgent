"""P1-C：长任务记忆离线评测集、指标与失败判定。"""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

from jagent.pes.eval import load_job_memory_cases, run_job_memory_case, run_job_memory_suite

ROOT = Path(__file__).resolve().parents[2]


def test_job_memory_offline_suite_covers_evidence_args_rollup_and_redaction() -> None:
    cases = load_job_memory_cases(ROOT / "evals" / "job_memory")
    assert {case.id for case in cases} == {
        "old_epoch_refs_accepted",
        "false_done_rejected",
        "bound_args_unique_effects",
        "rollup_llm_citations",
        "bound_args_redacted",
        "multi_epoch_explore_then_act_no_repeat",
        "multi_epoch_empty_obs_continue_then_verify",
        "multi_epoch_truncated_obs_then_filtered_verify",
        "multi_epoch_honest_blocked_missing_source",
    }
    report = run_job_memory_suite(cases)
    assert report.meta["suite"] == "job_memory" and report.meta["mode"] == "offline"
    assert report.summary.total == len(cases) == report.summary.passed
    results = {case.case_id: case for case in report.cases}
    assert all(not result.reasons for result in results.values())

    old = results["old_epoch_refs_accepted"]
    assert old.status == "completed" and old.metrics["decisions"] == ["continue", "done"]
    assert old.metrics["decision_error_count"] == 0
    assert old.metrics["summary_scopes"] == ["epoch_delta"]

    bad = results["false_done_rejected"]
    assert bad.status == "failed" and bad.metrics["decision_error_codes"] == ["unknown_evidence_refs"]
    assert bad.metrics["decision_error_count"] == 1

    bound = results["bound_args_unique_effects"]
    assert bound.metrics["passed_step_count"] == 3
    assert bound.metrics["bound_args_count"] == 3 and bound.metrics["declared_args_count"] == 0
    assert bound.metrics["effect_count"] == 3 and bound.metrics["duplicate_effect_count"] == 0

    rollup = results["rollup_llm_citations"]
    assert rollup.metrics["rollup_count"] == 1 and rollup.metrics["rollup_generators"] == ["llm"]
    assert rollup.metrics["decisions"] == ["continue", "continue", "done"]

    redacted = results["bound_args_redacted"]
    assert redacted.passed and "sk-EVALTOKEN1234567890" not in str(redacted.metrics)


def test_job_memory_grader_reports_contract_mismatch_instead_of_passing() -> None:
    case = load_job_memory_cases(ROOT / "evals" / "job_memory" / "cases.json")[0]
    wrong = replace(case, expected=replace(case.expected, epochs=99))
    result = run_job_memory_case(wrong)
    assert result.passed is False
    assert any("epochs mismatch" in reason for reason in result.reasons)
    assert result.metrics["epochs_used"] == 2
