"""V8 结论投影（Verdict）：五套词表 → 三个词。

**结论不是执行结果。** 一次结论 = 对某个环境的某个行为、一条被声明的期望，
得到 `pass` / `fail` / `undecidable`，并注明是谁判的（`assertion` / `standard` / `human`）。

设计边界（D-062 / I10 不动）：

* `run.completed` / `run.failed` **不参与结论**——它们只表示执行生命周期；
  "跑完了"永远不能写成"通过"。
* `step.verification`（contract / execution_only / not_applicable）是**证据等级**，
  也不参与结论；它最多出现在证据区。
* 没有声明任何期望 ⇒ `undecidable`（"没有声明任何期望"），绝不写成 `pass`。

本模块是**纯派生**：只读标准档案、签发账本、旧 TestRun JSON 与事件流；
不写事件、不新增存储、不调模型、不碰工具。幂等：同样的输入必得同样的输出。
"""

from __future__ import annotations

import time
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .contracts import event_parts, payload_run_id
from .standards import (
    StandardRecord,
    evaluate_run,
    load_signed_verdicts,
    load_standards,
)

SCHEMA_VERSION = 1

#: 结论只有三个词。
OUTCOMES: tuple[str, ...] = ("pass", "fail", "undecidable")
#: 谁判的：机器断言 / 标准库 / 人签字。
BASES: tuple[str, ...] = ("assertion", "standard", "human")

_STANDARD_OUTCOME: dict[str, str] = {"hit": "pass", "miss": "fail", "undecidable": "undecidable"}
_SIGNED_OUTCOME: dict[str, str] = {"signed": "pass", "rejected": "fail"}
_TEST_VERDICT_OUTCOME: dict[str, str] = {"passed": "pass", "failed": "fail"}
_OUTCOME_RANK: dict[str, int] = {"fail": 0, "undecidable": 1, "pass": 2}

_EMPTY_REASON = "没有声明任何期望"


@dataclass(frozen=True)
class VerdictItem:
    """一条结论：一条期望 × 一份证据 × 一个判定。"""

    subject: dict[str, str]
    expectation: dict[str, Any]
    outcome: str
    basis: str
    detail: str
    evidence: dict[str, Any]
    resolves: str | None
    at: str
    source: dict[str, Any]

    @classmethod
    def from_parts(
        cls,
        *,
        subject: dict[str, str],
        expectation: dict[str, Any],
        outcome: str,
        basis: str,
        detail: str,
        evidence: dict[str, Any],
        resolves: str | None,
        at: str,
        source: dict[str, Any],
    ) -> VerdictItem:
        if outcome not in OUTCOMES:
            raise ValueError(f"unknown verdict outcome: {outcome!r}")
        if basis not in BASES:
            raise ValueError(f"unknown verdict basis: {basis!r}")
        return cls(
            subject=subject,
            expectation=expectation,
            outcome=outcome,
            basis=basis,
            detail=detail,
            evidence=evidence,
            resolves=resolves,
            at=at,
            source=source,
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "subject": dict(self.subject),
            "expectation": dict(self.expectation),
            "outcome": self.outcome,
            "basis": self.basis,
            "detail": self.detail,
            "evidence": dict(self.evidence),
            "resolves": self.resolves,
            "at": self.at,
            "source": dict(self.source),
        }


# --------------------------------------------------------------------------- #
# 映射：标准 / 签发 / 旧 TestRun
# --------------------------------------------------------------------------- #


def item_from_standard(
    *,
    verdict: Any,
    record: StandardRecord | None,
    run_id: str,
    at: str,
) -> VerdictItem:
    """标准求值 → 结论。``hit/miss/undecidable`` 一对一映射。"""
    outcome = _STANDARD_OUTCOME.get(str(verdict.verdict), "undecidable")
    step_id = record.assertion.step_id if record is not None else ""
    env_id = record.env_id if record is not None else ""
    return VerdictItem.from_parts(
        subject={"env_id": env_id, "operation": "", "step_id": step_id},
        expectation={"target": "standard", "op": str(verdict.verdict), "expected": verdict.business},
        outcome=outcome,
        basis="standard",
        detail=str(verdict.detail or ""),
        evidence={"run_id": run_id, "step_id": step_id, "seqs": []},
        resolves=None,
        at=at,
        source={"kind": "standard", "id": str(verdict.standard_id), "legacy": False},
    )


def item_from_signed(*, entry: dict[str, Any], record: Any, run_id: str, at: str) -> VerdictItem | None:
    """人签字 → 结论（把 undecidable 变成 pass/fail）。决定值非法时返回 None。"""
    decision = str(entry.get("decision") or "")
    outcome = _SIGNED_OUTCOME.get(decision)
    if outcome is None:
        return None
    standard_id = str(entry.get("standard_id") or "")
    step_id = record.assertion.step_id if record is not None else ""
    env_id = record.env_id if record is not None else ""
    reason = str(entry.get("reason") or "")
    return VerdictItem.from_parts(
        subject={"env_id": env_id, "operation": "", "step_id": step_id},
        expectation={"target": "standard", "op": decision, "expected": None},
        outcome=outcome,
        basis="human",
        detail=reason or f"人工{decision}",
        evidence={"run_id": run_id, "step_id": step_id, "seqs": []},
        resolves=standard_id,
        at=at,
        source={"kind": "human", "id": standard_id, "legacy": False},
    )


def item_from_run_report(run_id: str, report: dict[str, Any]) -> VerdictItem:
    """V8 run 里工具报告（test.run）→ 一条总体结论。"""
    plan_id = str(report.get("plan_id") or "")
    summary = str(report.get("summary") or "")
    return VerdictItem.from_parts(
        subject={
            "env_id": "",
            "operation": f"测试计划 {plan_id}" if plan_id else "测试执行",
            "step_id": "",
        },
        expectation={"target": "test", "op": "verdict", "expected": summary},
        outcome=str(report.get("outcome") or "undecidable"),
        basis="assertion",
        detail=summary or "工具报告没有摘要",
        evidence={"run_id": run_id, "step_id": "", "seqs": list(report.get("seqs") or [])},
        resolves=None,
        at=str(report.get("at") or ""),
        source={"kind": "run", "id": run_id, "legacy": False},
    )


def items_from_test_run(test_run: dict[str, Any]) -> list[VerdictItem]:
    """旧 TestRun JSON → 结论（迁移期只读投影，不重写文件）。

    每条 assertion 一条结论；步失败且没有断言时记一条「判不了」（不假装评估）。
    """
    env_id = str(test_run.get("env_id") or "")
    test_run_id = str(test_run.get("test_run_id") or "")
    at = str(test_run.get("finished_at") or test_run.get("started_at") or "")
    items: list[VerdictItem] = []
    results = test_run.get("results")
    for result in results if isinstance(results, list) else []:
        if not isinstance(result, dict):
            continue
        step_id = str(result.get("step_id") or "")
        method = str(result.get("method") or "")
        path = str(result.get("path") or "")
        operation = f"{method} {path}".strip()
        assertions = result.get("assertions")
        rows = assertions if isinstance(assertions, list) else []
        if not rows:
            error = str(result.get("error") or "")
            items.append(
                VerdictItem.from_parts(
                    subject={"env_id": env_id, "operation": operation, "step_id": step_id},
                    expectation={"target": "step", "op": "verdict", "expected": "至少一条断言"},
                    outcome="undecidable",
                    basis="assertion",
                    detail=error or "该步没有断言，无法判定",
                    evidence={"test_run_id": test_run_id, "step_id": step_id, "seqs": []},
                    resolves=None,
                    at=at,
                    source={"kind": "test_run", "id": test_run_id, "legacy": True},
                )
            )
            continue
        for row in rows:
            if not isinstance(row, dict):
                continue
            status = str(row.get("status") or "")
            reason = str(row.get("reason") or "")
            expected = row.get("expected")
            actual = row.get("actual")
            items.append(
                VerdictItem.from_parts(
                    subject={"env_id": env_id, "operation": operation, "step_id": step_id},
                    expectation={
                        "target": str(row.get("target") or ""),
                        "op": str(row.get("op") or ""),
                        "expected": expected,
                    },
                    outcome="pass" if status == "passed" else "fail",
                    basis="assertion",
                    detail=reason or f"期望 {expected!r}，实际 {actual!r}",
                    evidence={"test_run_id": test_run_id, "step_id": step_id, "seqs": []},
                    resolves=None,
                    at=at,
                    source={"kind": "test_run", "id": test_run_id, "legacy": True},
                )
            )
    return items


# --------------------------------------------------------------------------- #
# 汇总
# --------------------------------------------------------------------------- #


def _subject_key(item: VerdictItem) -> str:
    env_id = str(item.subject.get("env_id") or "")
    operation = str(item.subject.get("operation") or "")
    step_id = str(item.subject.get("step_id") or "")
    return f"{env_id}|{operation or ('step:' + step_id)}"


def _outcome_of(items: Sequence[VerdictItem]) -> str:
    outcomes = {item.outcome for item in items}
    if "fail" in outcomes:
        return "fail"
    if "undecidable" in outcomes:
        return "undecidable"
    return "pass"


def rollup(items: Sequence[VerdictItem]) -> dict[str, Any]:
    """汇总：任一 fail → fail；否则任一 undecidable → undecidable；否则 pass。

    0 条期望 ⇒ undecidable（"没有声明任何期望"）：跑完了不等于通过。
    """
    total = len(items)
    counts = {"pass": 0, "fail": 0, "undecidable": 0}
    for item in items:
        counts[item.outcome] = counts.get(item.outcome, 0) + 1
    groups: dict[str, list[VerdictItem]] = {}
    for item in items:
        groups.setdefault(_subject_key(item), []).append(item)
    group_rows = [
        {
            "key": key,
            "subject": dict(members[0].subject),
            "outcome": _outcome_of(members),
            "total": len(members),
            "pass": sum(1 for m in members if m.outcome == "pass"),
            "fail": sum(1 for m in members if m.outcome == "fail"),
            "undecidable": sum(1 for m in members if m.outcome == "undecidable"),
        }
        for key, members in groups.items()
    ]
    group_rows.sort(key=lambda row: (_OUTCOME_RANK[str(row["outcome"])], str(row["key"])))
    payload: dict[str, Any] = {
        "outcome": _outcome_of(items) if total else "undecidable",
        "total": total,
        **counts,
        "groups": group_rows,
    }
    if total == 0:
        payload["reason"] = _EMPTY_REASON
    return payload


# --------------------------------------------------------------------------- #
# 组装
# --------------------------------------------------------------------------- #


def _group_events(events: Iterable[Any]) -> tuple[dict[str, list[Any]], dict[str, float]]:
    """一次扫描：按 run 分组事件，并记每个 run 的最后事件时间。"""
    by_run: dict[str, list[Any]] = {}
    last_at: dict[str, float] = {}
    for event in events:
        run_id = payload_run_id(event) if not isinstance(event, dict) else event.get("payload", {}).get("run_id")
        if not isinstance(run_id, str) or not run_id:
            continue
        by_run.setdefault(run_id, []).append(event)
        at = event.get("at") if isinstance(event, dict) else getattr(event, "at", None)
        if isinstance(at, (int, float)):
            last_at[run_id] = max(last_at.get(run_id, 0.0), float(at))
    return by_run, last_at


def _iso(at: float) -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(at))


def _event_at(event: Any) -> float:
    value = event.get("at") if isinstance(event, dict) else getattr(event, "at", None)
    return float(value) if isinstance(value, (int, float)) else 0.0


def test_verdict_of_events(events: Iterable[Any]) -> dict[str, Any] | None:
    """从 ``step.finished`` 观测里取工具报告（test.run）的测试结论。

    这是"由代码读事实"：报告里的 status_verdict 是工具确定性计算的结果，
    不是模型的说法。没有报告就返回 None（判不了 ≠ 失败）。
    """
    outcomes: list[str] = []
    summaries: list[str] = []
    plan_id = ""
    seqs: list[int] = []
    last_at = 0.0
    for event in events:
        event_type, payload = event_parts(event)
        if event_type != "step.finished":
            continue
        observations = payload.get("observations")
        if not isinstance(observations, dict):
            continue
        verdict = observations.get("status_verdict")
        if verdict not in _TEST_VERDICT_OUTCOME:
            continue
        outcomes.append(str(verdict))
        plan_id = plan_id or str(observations.get("plan_id") or "")
        summary = str(observations.get("summary") or "")
        if summary:
            summaries.append(summary)
        seq = event.get("seq") if isinstance(event, dict) else getattr(event, "seq", None)
        if isinstance(seq, int):
            seqs.append(seq)
        last_at = max(last_at, _event_at(event))
    if not outcomes:
        return None
    return {
        "outcome": "fail" if "failed" in outcomes else "pass",
        "plan_id": plan_id,
        "summary": "；".join(summaries),
        "seqs": seqs,
        "at": _iso(last_at) if last_at else "",
    }


def build_verdicts(
    root: str | Path,
    *,
    events: Iterable[Any] = (),
    run_ids: Sequence[str] = (),
    env_id: str | None = None,
    include_legacy: bool = True,
    legacy_test_runs: Sequence[dict[str, Any]] | None = None,
    limit: int = 500,
) -> dict[str, Any]:
    """组装结论列表 + 汇总。

    * ``events`` / ``run_ids``：标准库求值的输入（一次 run 的事件流）。
    * ``legacy_test_runs``：迁移期的旧 TestRun 投影；``None`` 且 ``include_legacy``
      时从 ``testplatform`` 数据根读（懒导入：kernel 顶层模块不依赖产品层）。
    * ``env_id``：只要这个环境的结论。
    """
    root = Path(root)
    by_run, last_at = _group_events(events)
    records: dict[str, StandardRecord] = {record.standard_id: record for record in load_standards(root).valid}

    wanted: list[str] = list(run_ids) if run_ids else list(by_run)
    items: list[VerdictItem] = []
    for run_id in wanted:
        events = by_run.get(run_id, [])
        report = evaluate_run(root, events, run_id)
        at = _iso(last_at[run_id]) if run_id in last_at else ""
        for verdict in report.verdicts:
            record = records.get(str(verdict.standard_id))
            items.append(item_from_standard(verdict=verdict, record=record, run_id=run_id, at=at))
        # 工具报告（test.run）也进同一个结论出口：这是"由代码读事实"。
        tool_report = test_verdict_of_events(events)
        if tool_report is not None:
            items.append(item_from_run_report(run_id, tool_report))

    items = _apply_signed(items, root=root, run_ids=run_ids, records=records)
    items.extend(_legacy_items(root, legacy_test_runs, include_legacy=include_legacy))

    if env_id:
        items = [item for item in items if str(item.subject.get("env_id") or "") == env_id]
    items.sort(key=lambda item: (item.at, str(item.source.get("id") or "")), reverse=True)
    summary = rollup(items)
    truncated = max(0, len(items) - limit)
    return {
        "schema_version": SCHEMA_VERSION,
        "generated_at": _iso(time.time()),
        "items": [item.to_dict() for item in items[:limit]],
        "rollup": summary,
        "truncated": truncated,
    }


def _apply_signed(
    items: list[VerdictItem],
    *,
    root: Path,
    run_ids: Sequence[str],
    records: dict[str, StandardRecord],
) -> list[VerdictItem]:
    """签发账本覆盖同 key 的 `undecidable`（人签字 = 把判不了变成 pass/fail）。"""
    ledger = load_signed_verdicts(root)
    index = {
        (str(item.evidence.get("run_id") or ""), str(item.source.get("id") or "")): pos
        for pos, item in enumerate(items)
    }
    for record in ledger:
        if not isinstance(record, dict):
            continue
        run_id = str(record.get("run_id") or "")
        if run_ids and run_id not in run_ids:
            continue
        at = str(record.get("at") or "")
        entries = record.get("entries")
        for entry in entries if isinstance(entries, list) else []:
            if not isinstance(entry, dict):
                continue
            standard_id = str(entry.get("standard_id") or "")
            human = item_from_signed(entry=entry, record=records.get(standard_id), run_id=run_id, at=at)
            if human is None:
                continue
            pos = index.get((run_id, standard_id))
            if pos is None:
                items.append(human)
                index[(run_id, standard_id)] = len(items) - 1
            else:
                items[pos] = human
    return items


def _legacy_items(
    root: Path,
    legacy_test_runs: Sequence[dict[str, Any]] | None,
    *,
    include_legacy: bool,
) -> list[VerdictItem]:
    runs: Sequence[dict[str, Any]]
    if legacy_test_runs is not None:
        runs = legacy_test_runs
    elif include_legacy:
        from .testplatform.runner import list_test_runs  # 懒导入：产品层读取，不进 kernel

        runs = list_test_runs(root)
    else:
        runs = ()
    items: list[VerdictItem] = []
    for run in runs:
        if isinstance(run, dict):
            items.extend(items_from_test_run(run))
    return items


__all__ = [
    "BASES",
    "OUTCOMES",
    "SCHEMA_VERSION",
    "VerdictItem",
    "build_verdicts",
    "item_from_signed",
    "item_from_standard",
    "items_from_test_run",
    "rollup",
]
