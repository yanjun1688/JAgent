"""标准绑定接口（Wave C1）：标准不再绑某次运行的 step_id，而是绑接口。

旧格式（step_id）保留可用；新格式（ operation = "GET /path" ）让标准能套到任何
同接口的步骤上。版本号是结论可归因的前提：接口没变、标准变了，不能混为一谈。
"""

from __future__ import annotations

from pathlib import Path

import pytest

from jagent.standards import (
    StandardAssertion,
    StandardError,
    StandardRecord,
    evaluate_run,
    load_standards,
    save_standard,
)


def _record(
    standard_id: str,
    *,
    operation: str = "",
    step_id: str = "",
    version: int = 1,
    expected: int = 200,
) -> StandardRecord:
    return StandardRecord(
        standard_id=standard_id,
        env_id="demo",
        scene="商品列表",
        business="商品列表返回 200",
        assertion=StandardAssertion(
            predicate="status_eq",
            step_id=step_id,
            expected=expected,
            operation=operation,
        ),
        source_run_id="run_seed",
        version=version,
    )


def _events() -> list[dict]:
    return [
        {
            "type": "step.finished",
            "payload": {
                "step_id": "s1",
                "status": "ok",
                "observations": {"status": 200, "method": "GET", "path": "/api/v1/products"},
            },
        }
    ]


def test_operation_bound_standard_matches_any_step_on_that_interface(tmp_path: Path) -> None:
    save_standard(tmp_path, _record("op_rule", operation="GET /api/v1/products"))

    report = evaluate_run(tmp_path, _events(), "run_1")

    (verdict,) = report.verdicts
    assert verdict.verdict == "hit"
    assert "实际 200" in verdict.detail


def test_operation_bound_standard_does_not_match_another_path(tmp_path: Path) -> None:
    save_standard(tmp_path, _record("op_rule", operation="GET /api/v1/orders"))

    report = evaluate_run(tmp_path, _events(), "run_1")

    assert report.verdicts[0].verdict == "undecidable"


def test_legacy_step_binding_still_works(tmp_path: Path) -> None:
    save_standard(tmp_path, _record("legacy_rule", step_id="s1"))

    report = evaluate_run(tmp_path, _events(), "run_1")

    assert report.verdicts[0].verdict == "hit"


def test_version_round_trips_through_json(tmp_path: Path) -> None:
    save_standard(tmp_path, _record("v_rule", operation="GET /api/v1/products", version=3))

    (record,) = load_standards(tmp_path).valid

    assert record.version == 3


def test_a_standard_must_bind_exactly_one_target(tmp_path: Path) -> None:
    with pytest.raises(StandardError, match="operation"):
        save_standard(tmp_path, _record("bad_rule"))

    with pytest.raises(StandardError, match="operation"):
        save_standard(
            tmp_path,
            _record("bad_rule", operation="GET /api/v1/products", step_id="s1"),
        )


def test_operation_must_look_like_method_plus_path(tmp_path: Path) -> None:
    with pytest.raises(StandardError, match="operation"):
        save_standard(tmp_path, _record("bad_op", operation="products"))


def _body_events(body: str) -> list[dict]:
    return [
        {
            "type": "step.finished",
            "payload": {
                "step_id": "s1",
                "status": "ok",
                "observations": {
                    "status": 200,
                    "method": "GET",
                    "path": "/api/v1/products",
                    "body": body,
                },
            },
        }
    ]


def test_field_present_hits_when_the_field_exists(tmp_path: Path) -> None:
    save_standard(
        tmp_path,
        StandardRecord(
            standard_id="has_name",
            env_id="demo",
            scene="商品列表",
            business="返回体包含 name",
            assertion=StandardAssertion(
                predicate="field_present",
                operation="GET /api/v1/products",
                field="body_json.name",
            ),
            source_run_id="run_seed",
        ),
    )

    hit = evaluate_run(tmp_path, _body_events('{"name": "demo"}'), "run_1")
    miss = evaluate_run(tmp_path, _body_events('{"id": "p1"}'), "run_2")

    assert hit.verdicts[0].verdict == "hit"
    assert miss.verdicts[0].verdict == "miss"
