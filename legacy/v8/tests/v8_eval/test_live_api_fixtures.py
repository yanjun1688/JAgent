"""Live API 评估资产的自校验：schema、case/check 对齐、无敏感值。

这组 fixture 是 live（真实模型 + Docker）评估的输入，不进离线 v1 语料；
测试只做静态校验，不启动 Docker、不调用模型。
"""

from __future__ import annotations

import json
import pathlib
import tomllib

LIVE_ROOT = pathlib.Path(__file__).resolve().parents[1] / "fixtures" / "live_api"
CASES_DIR = LIVE_ROOT / "cases"
SUITE_PATH = LIVE_ROOT / "live_api.toml"

#: v1 已存在 + live 套件计划新增的 check kind（runner 实现前先冻结声明）。
ALLOWED_CHECK_KINDS = {
    "run_verdict",
    "turn_outcome",
    "steps_passed_min",
    "verify_consistent",
    "budget_within",
    "approvals",
    "clarify_asked",
    "advice_delivered",
    "verification_steps",
    "step_started_max",
    "event_count",
    "replay_consistent",
    # live API 新增
    "plan_steps_min",
    "http_paths_prefix",
    "http_step_status",
    "http_no_error_pass",
    "http_no_unresolved_binding",
    "http_header_from_step",
    "secret_absent",
}

SECRET_MARKERS = ("eyJ", "QaPass123", "Customer123", "Admin123", "qa_2026", "qa2_2026")


def _json_cases() -> dict[str, dict]:
    cases: dict[str, dict] = {}
    for path in sorted(CASES_DIR.glob("*.json")):
        data = json.loads(path.read_text(encoding="utf-8"))
        assert data["schema"] == "live_api.case.v1", path
        case_id = data["case_id"]
        assert case_id == path.stem, f"{path.name} 与 case_id 不一致"
        cases[case_id] = data
    return cases


def test_live_api_cases_and_suite_are_aligned() -> None:
    cases = _json_cases()
    suite = tomllib.loads(SUITE_PATH.read_text(encoding="utf-8"))

    assert suite["schema"] == "live_api.tasks.v1"
    assert set(suite["case"]) == set(cases), "live_api.toml 与 cases/*.json 的 case_id 不一致"
    assert len(cases) == 7

    for case_id, case in cases.items():
        assert case["status"] in {"baseline_fail", "fixed", "skipped"}
        assert case["severity"] in {"P0", "P1", "P2"}
        assert case["prompt"].strip(), case_id
        assert case["source_runs"] or case["source_sessions"], case_id
        assert case["checks"], case_id
        assert case["first_blocker"], case_id
        assert case["redaction"]["applied"] is True, case_id

    for case_id, task in suite["case"].items():
        assert task["turns"], case_id
        assert task["checks"], case_id
        assert task["source_runs"] or task["source_sessions"], case_id
        assert task["sut"] == "jagent_store", case_id
        assert task["env"] == "jagent_store", case_id
        for check in task["checks"]:
            assert check["kind"] in ALLOWED_CHECK_KINDS, (case_id, check["kind"])


def test_live_api_suite_stays_out_of_runtime_config() -> None:
    """live 套件不能进 jagent/config/：config_hash 覆盖 config/**，会污染 v1 基线。"""

    assert "config" not in LIVE_ROOT.parts
    assert SUITE_PATH.parts[-3:] == ("fixtures", "live_api", "live_api.toml")


def test_live_api_fixtures_contain_no_secrets() -> None:
    for path in [SUITE_PATH, *CASES_DIR.glob("*.json")]:
        text = path.read_text(encoding="utf-8")
        for marker in SECRET_MARKERS:
            assert marker not in text, f"{path.name} 含敏感标记 {marker!r}"
        assert "Bearer ey" not in text
