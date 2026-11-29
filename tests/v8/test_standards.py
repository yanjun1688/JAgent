"""M5 标准库与求值投影（W3）。

裁决落定（D-088 用户三选一）：标准入库与签发**都走数据根文件**（memory.md
先例——用户数据权威存储在数据根，不在事件库）；求值是**纯派生投影**
（run 完成后代码求值，D-062 零改动，标准命中是评估事实不是验证事实）；
计划级聚合确认暂缓（W3 缩水，确认卡沿用现有单步 gate）。

命中呈现词汇纪律：不借"已验证/verified"措辞——它是评估结果。
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from jagent.standards import (
    StandardAssertion,
    StandardRecord,
    StandardsReport,
    StandardsScan,
    StandardError,
    StandardVerdict,
    compare_reports,
    evaluate_run,
    load_standards,
    save_standard,
)

PHONE = "13812345678"
ORDER = "ORD-1001"


def _record(standard_id: str = "order_paid", **overrides) -> StandardRecord:
    fields = {
        "standard_id": standard_id,
        "env_id": "demo",
        "scene": "下单主链路",
        "business": "订单终态 = 已支付",
        "assertion": StandardAssertion(
            predicate="field_eq", step_id="confirm", field="body_json.status", expected="PAID"
        ),
        "source_run_id": "run_src",
    }
    fields.update(overrides)
    return StandardRecord(**fields)


def _step_finished(step_id: str, observations: dict) -> dict:
    return {
        "type": "step.finished",
        "payload": {"step_id": step_id, "status": "ok", "observations": observations},
    }


def _probe_events() -> list[dict]:
    return [
        _step_finished(
            "probe",
            {"status": 200, "body": json.dumps({"orders": [{"order_id": ORDER, "phone": PHONE}]})},
        ),
        _step_finished("create", {"status": 201, "body": json.dumps({"order_id": ORDER})}),
        _step_finished(
            "confirm",
            {"status": 200, "body": json.dumps({"order_id": ORDER, "status": "PAID"})},
        ),
    ]


# --------------------------------------------------------------------------- #
# 存储：total 扫描 / 校验 / 软删（environments 同款纪律）
# --------------------------------------------------------------------------- #


def test_save_and_load_roundtrip(tmp_path: Path) -> None:
    save_standard(tmp_path, _record())
    scan = load_standards(tmp_path)
    assert scan == StandardsScan(valid=(_record(),), invalid=())


def test_save_rejects_unknown_predicate_and_bad_id(tmp_path: Path) -> None:
    """Given 未知谓词（fail-closed：求值器不认识的一律拒绝入库）与坏 ID，
    When 保存，Then 逐条拒绝；磁盘不留半份文件。"""
    cases = [
        _record(
            assertion=StandardAssertion(predicate="llm_says_ok", step_id="confirm", expected=True)
        ),
        _record(standard_id="Upper"),
        _record(scene=""),
    ]
    for record in cases:
        with pytest.raises(StandardError):
            save_standard(tmp_path, record)
    assert not (tmp_path / "standards").exists() or not any((tmp_path / "standards").iterdir())


def test_broken_records_visible_not_fatal(tmp_path: Path) -> None:
    """Given 坏 JSON 与未知字段档案，When 扫描，Then 进 invalid 明细不抛穿。"""
    save_standard(tmp_path, _record("good_std"))
    directory = tmp_path / "standards"
    (directory / "broken_std.json").write_text("{nope", encoding="utf-8")
    bad = _record("bad_std").to_json()
    bad["mystery"] = 1
    (directory / "bad_std.json").write_text(json.dumps(bad, ensure_ascii=False), encoding="utf-8")
    scan = load_standards(tmp_path)
    assert [item.standard_id for item in scan.valid] == ["good_std"]
    assert {item.standard_id for item in scan.invalid} == {"broken_std", "bad_std"}


def test_delete_is_soft(tmp_path: Path) -> None:
    save_standard(tmp_path, _record())
    from jagent.standards import delete_standard

    delete_standard(tmp_path, "order_paid")
    assert load_standards(tmp_path).valid[0].status == "deleted"


def test_disabled_standards_are_not_evaluated(tmp_path: Path) -> None:
    """Given 停用的标准，When 求值，Then 不出现在报告里（停用=退出评估，历史保留）。"""
    save_standard(tmp_path, _record("order_paid"))
    save_standard(tmp_path, _record("order_paid", status="disabled"))
    report = evaluate_run(tmp_path, _probe_events(), "run_x")
    assert report.verdicts == ()


# --------------------------------------------------------------------------- #
# 求值投影：三类谓词，命中/未命中/判不了
# --------------------------------------------------------------------------- #


def test_evaluate_field_eq_and_status_eq(tmp_path: Path) -> None:
    save_standard(tmp_path, _record("order_paid"))  # field_eq body_json.status == PAID
    save_standard(
        tmp_path,
        _record(
            "create_201",
            scene="建单成功",
            business="建单返回 201",
            assertion=StandardAssertion(predicate="status_eq", step_id="create", expected=201),
        ),
    )
    report = evaluate_run(tmp_path, _probe_events(), "run_x")
    by_id = {verdict.standard_id: verdict for verdict in report.verdicts}
    assert by_id["order_paid"].verdict == "hit"
    assert "PAID" in by_id["order_paid"].detail
    assert by_id["create_201"].verdict == "hit"
    assert report.run_id == "run_x"


def test_evaluate_miss_shows_expected_vs_actual(tmp_path: Path) -> None:
    save_standard(tmp_path, _record("order_paid", assertion=StandardAssertion(
        predicate="field_eq", step_id="confirm", field="body_json.status", expected="CANCELLED"
    )))
    report = evaluate_run(tmp_path, _probe_events(), "run_x")
    assert report.verdicts[0].verdict == "miss"
    assert "CANCELLED" in report.verdicts[0].detail and "PAID" in report.verdicts[0].detail


def test_evaluate_observation_present_and_undecidable(tmp_path: Path) -> None:
    """Given observation_present 命中 + 引用不存在步的标准，When 求值，
    Then 前者 hit、后者 undecidable（判不了的原因人话可见）——这是待签发候选。"""
    save_standard(
        tmp_path,
        _record(
            "has_status",
            scene="有状态码",
            business="探针返回了状态码",
            assertion=StandardAssertion(predicate="observation_present", step_id="probe", field="status"),
        ),
    )
    save_standard(
        tmp_path,
        _record(
            "ghost_step",
            scene="幽灵步",
            business="不存在的步",
            assertion=StandardAssertion(predicate="status_eq", step_id="nope", expected=200),
        ),
    )
    report = evaluate_run(tmp_path, _probe_events(), "run_x")
    by_id = {verdict.standard_id: verdict for verdict in report.verdicts}
    assert by_id["has_status"].verdict == "hit"
    assert by_id["ghost_step"].verdict == "undecidable"
    assert "nope" in by_id["ghost_step"].detail


def test_evaluate_is_pure_projection(tmp_path: Path) -> None:
    """Given 求值两次，When 对照，Then 幂等一致（纯投影，重放可复算）。"""
    save_standard(tmp_path, _record())
    first = evaluate_run(tmp_path, _probe_events(), "run_x")
    second = evaluate_run(tmp_path, _probe_events(), "run_x")
    assert first == second


# --------------------------------------------------------------------------- #
# 重跑差异（F7 简版）：只列差异，不判原因
# --------------------------------------------------------------------------- #


def test_compare_reports_three_states(tmp_path: Path) -> None:
    previous = StandardsReport(
        run_id="run_prev",
        verdicts=(
            StandardVerdict("a", "场景A", "业务A", "hit", "v1"),
            StandardVerdict("b", "场景B", "业务B", "hit", "v1"),
            StandardVerdict("c", "场景C", "业务C", "hit", "v1"),
        ),
    )
    current = StandardsReport(
        run_id="run_cur",
        verdicts=(
            StandardVerdict("a", "场景A", "业务A", "hit", "v2"),
            StandardVerdict("b", "场景B", "业务B", "miss", "v2"),
            StandardVerdict("c", "场景C", "业务C", "undecidable", "v2"),
        ),
    )
    diff = compare_reports(current, previous)
    assert diff["passed"] == ["a"]
    assert diff["new_failures"] == ["b"]
    assert diff["invalidated"] == ["c"]
