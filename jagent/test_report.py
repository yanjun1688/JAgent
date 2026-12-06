"""测试报告读模型：把 ``test.run`` 写进产物库的报告取回来。

为什么单独一个模块：报告是**证据**，不是结论。结论已经在 `verdicts` 里做了聚合；
这里只负责"逐条断言为什么过/不过"——前端右栏展开时读它。

纯派生：只读事件流与产物库（注入的 ``read_text``），不写事件、不调模型。
产物必须先被本 run 的事件引用过才允许读（防按 id 枚举别人的产物）。
"""

from __future__ import annotations

import json
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import Any

from . import logsupport
from .contracts import event_parts

#: 单个报告产物的读取上限：再大就不是测试报告了，拒绝解析。
_MAX_REPORT_CHARS = 2_000_000


@dataclass(frozen=True)
class ReportRef:
    artifact_id: str
    plan_id: str
    status_verdict: str
    summary: str
    test_run_id: str
    step_id: str


def report_refs(events: Iterable[Any]) -> list[ReportRef]:
    """找出带测试结论的步骤所引用的产物（本 run 自己的证据）。"""
    refs: list[ReportRef] = []
    for event in events:
        event_type, payload = event_parts(event)
        if event_type != "step.finished":
            continue
        observations = payload.get("observations")
        if not isinstance(observations, dict):
            continue
        verdict = str(observations.get("status_verdict") or "")
        if verdict not in {"passed", "failed"}:
            continue
        artifacts = payload.get("artifact_refs")
        for artifact_id in artifacts if isinstance(artifacts, list) else []:
            if not isinstance(artifact_id, str) or not artifact_id:
                continue
            refs.append(
                ReportRef(
                    artifact_id=artifact_id,
                    plan_id=str(observations.get("plan_id") or ""),
                    status_verdict=verdict,
                    summary=str(observations.get("summary") or ""),
                    test_run_id=str(observations.get("test_run_id") or ""),
                    step_id=str(payload.get("step_id") or ""),
                )
            )
    return refs


def parse_report(text: str) -> dict[str, Any] | None:
    """报告产物必须是 JSON 对象且带 ``results`` 列表；其它一律不认。"""
    if len(text) > _MAX_REPORT_CHARS:
        return None
    try:
        data = json.loads(text)
    except ValueError:
        return None
    if not isinstance(data, dict):
        return None
    results = data.get("results")
    if not isinstance(results, list):
        return None
    return data


def build_report(events: Iterable[Any], read_text: Callable[[str], str]) -> dict[str, Any]:
    """组装「本次执行为什么过/不过」的逐条证据。"""
    refs = report_refs(events)
    for ref in refs:
        try:
            text = read_text(ref.artifact_id)
        except Exception as exc:  # noqa: BLE001 - 产物缺失/损坏都按"证据不可用"处理
            logsupport.warn(
                "test report artifact unreadable",
                artifact=ref.artifact_id,
                error=f"{type(exc).__name__}: {exc}",
            )
            continue
        data = parse_report(text)
        if data is None:
            continue
        return {
            "found": True,
            "artifact_id": ref.artifact_id,
            "plan_id": ref.plan_id,
            "status_verdict": ref.status_verdict,
            "summary": ref.summary,
            "test_run_id": ref.test_run_id,
            "steps": data.get("results") or [],
        }
    return {
        "found": False,
        "reason": "这次执行没有可解析的测试报告" if not refs else "测试报告产物不可读或不是有效报告",
    }


__all__ = ["ReportRef", "build_report", "parse_report", "report_refs"]
