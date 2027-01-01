"""非确定性故障调查引擎：多源信号聚合、证据时间线、BYO-LLM 根因排序与审批自愈。"""

from __future__ import annotations

import json
import uuid
from collections.abc import Mapping
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path
from typing import Any

from ..context.assembler import ContextAssembler, resolve_model_prompt
from ..ports import ModelPort, ModelUnavailable, NoModel
from .models import (
    IncidentRecord,
    IncidentStatus,
    ServiceRecord,
    assert_incident_transition,
    utc_now,
)
from .ports import OpsRuntimePort, TelemetryProbePort
from .runbooks import RunbookEngine
from .store import OpsStore

_INCIDENT_SYSTEM_PROMPT = (
    "你是资深 SRE 故障调查专家。根据证据时间线输出严格 JSON："
    '{"plain_summary": str, "blast_radius": str, '
    '"root_causes": [{"rank": int, "cause": str, "confidence": float, "evidence": str}], '
    '"proposed_runbook": {"runbook_id": str, "params": dict, "reason": str}}。'
    "proposed_runbook.runbook_id 必须从 health_check / collect_logs / restart_service / deploy_compose 中选择。"
)


def _extract_json(text: str) -> dict[str, Any] | None:
    cleaned = text.strip()
    if cleaned.startswith("```"):
        cleaned = cleaned.strip("`").removeprefix("json").strip()
    start, end = cleaned.find("{"), cleaned.rfind("}")
    if start < 0 or end <= start:
        return None
    try:
        obj = json.loads(cleaned[start : end + 1])
    except ValueError:
        return None
    return obj if isinstance(obj, dict) else None


def _heuristic_analysis(timeline: list[dict[str, Any]], svc: ServiceRecord) -> dict[str, Any]:
    critical_sigs = [item for item in timeline if item.get("severity") == "critical"]
    probe_down = any(item.get("source") == "http_probe" and item.get("severity") == "critical" for item in timeline)
    causes: list[dict[str, Any]] = []
    if probe_down:
        causes.append(
            {"rank": 1, "cause": "健康探活失败（服务未响应或返回 5xx）", "confidence": 0.82, "evidence": "http_probe"}
        )
    if critical_sigs:
        causes.append(
            {
                "rank": len(causes) + 1,
                "cause": str(critical_sigs[-1].get("summary") or "运行时出现严重告警信号"),
                "confidence": 0.68,
                "evidence": str(critical_sigs[-1].get("source") or "signal"),
            }
        )
    if not causes:
        causes.append(
            {
                "rank": 1,
                "cause": "未发现明显容器宕机，建议采集日志进一步排查",
                "confidence": 0.5,
                "evidence": "timeline",
            }
        )
    runbook = "restart_service" if probe_down else "health_check"
    return {
        "plain_summary": f"服务 {svc.name} 共聚合 {len(timeline)} 条证据，发现 {len(critical_sigs)} 条严重异常。",
        "blast_radius": f"影响服务 {svc.name} ({svc.base_url or 'local'}) 的可用性与关联接口。",
        "root_causes": causes,
        "proposed_runbook": {"runbook_id": runbook, "params": {}, "reason": "启发式规则建议优先探活或重启恢复"},
    }


class IncidentEngine:
    """非确定性故障调查与受控自愈引擎。"""

    def __init__(
        self,
        *,
        store: OpsStore,
        runtime: OpsRuntimePort,
        telemetry: TelemetryProbePort,
        runbooks: RunbookEngine,
        model: ModelPort | None = None,
        local_runtime: OpsRuntimePort | None = None,
        context_assembler: ContextAssembler | None = None,
    ) -> None:
        self.store = store
        self.runtime = runtime
        self.telemetry = telemetry
        self.runbooks = runbooks
        self.model: ModelPort = model or NoModel()
        self.local_runtime = local_runtime
        self.context_assembler = context_assembler

    def create_incident(self, service_id: str, *, title: str, severity: str = "warn") -> IncidentRecord:
        if self.store.get_service(service_id) is None:
            raise KeyError(f"service not found: {service_id}")
        clean_title = title.strip()
        if not clean_title:
            raise ValueError("故障标题不能为空")
        now = utc_now()
        inc = IncidentRecord(
            incident_id=f"inc_{uuid.uuid4().hex[:10]}",
            service_id=service_id,
            title=clean_title,
            severity=severity.strip() or "warn",
            status=IncidentStatus.OPEN.value,
            created_at=now,
            updated_at=now,
        )
        return self.store.save_incident(inc)

    def _collect_timeline(self, svc: ServiceRecord) -> list[dict[str, Any]]:
        ws = Path(svc.workspace_path)
        rt = (
            self.local_runtime
            if (svc.runtime_mode == "local_process" and self.local_runtime is not None)
            else self.runtime
        )
        with ThreadPoolExecutor(max_workers=3) as pool:
            f_ps = pool.submit(rt.container_status, ws, svc.compose_file)
            f_logs = pool.submit(rt.container_logs, ws, svc.compose_file, tail=60)
            f_probe = pool.submit(self.telemetry.probe_http, svc.health_url) if svc.health_url else None
            ps = f_ps.result()
            logs = f_logs.result()
            probe = f_probe.result() if f_probe is not None else {"ok": True, "status_code": 200}
        now = utc_now()
        timeline: list[dict[str, Any]] = [
            {
                "ts": now,
                "source": "docker_ps",
                "severity": "info" if ps.ok else "critical",
                "summary": ps.stdout[:300] or ps.stderr[:300] or "no containers",
            },
            {
                "ts": now,
                "source": "container_logs",
                "severity": "warn" if ("ERROR" in logs.stdout or not logs.ok) else "info",
                "summary": (logs.stdout or logs.stderr)[-400:],
            },
            {
                "ts": now,
                "source": "http_probe",
                "severity": "info" if probe.get("ok") else "critical",
                "summary": f"status={probe.get('status_code')} latency={probe.get('latency_ms', 0)}ms",
            },
        ]
        for sig in self.store.list_signals(service_id=svc.service_id, limit=10):
            timeline.append({"ts": sig.ts, "source": sig.source, "severity": sig.severity, "summary": sig.summary})
        for ex in self.store.list_executions(service_id=svc.service_id)[:5]:
            timeline.append(
                {
                    "ts": ex.updated_at,
                    "source": "runbook",
                    "severity": "critical" if ex.status == "failed" else "info",
                    "summary": f"{ex.runbook_id} -> {ex.status}",
                }
            )
        timeline.sort(key=lambda item: str(item.get("ts") or ""))
        return timeline

    def _analyze_with_llm(self, svc: ServiceRecord, timeline: list[dict[str, Any]]) -> tuple[str, dict[str, Any]]:
        if isinstance(self.model, NoModel):
            return "heuristic", _heuristic_analysis(timeline, svc)
        prompt = json.dumps({"service": svc.name, "base_url": svc.base_url, "timeline": timeline}, ensure_ascii=False)
        system, prompt = resolve_model_prompt(
            self.context_assembler,
            session_id=f"ops_incident:{svc.service_id}",
            purpose="incident_analysis",
            role_text=_INCIDENT_SYSTEM_PROMPT,
            prompt_text=prompt,
        )
        try:
            reply = self.model.complete(
                system=system,
                prompt=prompt,
                temperature=0.1,
            )
            parsed = _extract_json(reply.text)
            if parsed and isinstance(parsed.get("root_causes"), list):
                return "llm", parsed
        except (ModelUnavailable, RuntimeError, ValueError):
            pass
        return "heuristic", _heuristic_analysis(timeline, svc)

    def investigate(self, incident_id: str) -> IncidentRecord:
        inc = self.store.get_incident(incident_id)
        if inc is None:
            raise KeyError(f"incident not found: {incident_id}")
        svc = self.store.get_service(inc.service_id)
        if svc is None:
            raise KeyError(f"service not found: {inc.service_id}")
        assert_incident_transition(inc.status, IncidentStatus.INVESTIGATING)
        timeline = self._collect_timeline(svc)
        mode, analysis = self._analyze_with_llm(svc, timeline)
        assert_incident_transition(IncidentStatus.INVESTIGATING, IncidentStatus.AWAITING_APPROVAL)
        updated = replace(
            inc,
            status=IncidentStatus.AWAITING_APPROVAL.value,
            analysis_mode=mode,
            evidence_timeline=timeline,
            root_causes=list(analysis.get("root_causes") or []),
            blast_radius=str(analysis.get("blast_radius") or ""),
            plain_summary=str(analysis.get("plain_summary") or ""),
            proposed_runbook=dict(analysis.get("proposed_runbook") or {}),
            updated_at=utc_now(),
        )
        return self.store.save_incident(updated)

    def remediate(self, incident_id: str, *, override_runbook: Mapping[str, Any] | None = None) -> IncidentRecord:
        inc = self.store.get_incident(incident_id)
        if inc is None:
            raise KeyError(f"incident not found: {incident_id}")
        proposal = dict(override_runbook or inc.proposed_runbook)
        rb_id = str(proposal.get("runbook_id") or "health_check")
        params = dict(proposal.get("params") or {})
        ex = self.runbooks.trigger(inc.service_id, rb_id, params)
        target_status = IncidentStatus.MITIGATED if ex.status == "succeeded" else IncidentStatus.AWAITING_APPROVAL
        if inc.status != target_status.value:
            assert_incident_transition(inc.status, target_status)
        updated = replace(
            inc,
            status=target_status.value,
            remediation_exec_id=ex.exec_id,
            updated_at=utc_now(),
        )
        return self.store.save_incident(updated)

    def resolve(self, incident_id: str) -> IncidentRecord:
        inc = self.store.get_incident(incident_id)
        if inc is None:
            raise KeyError(f"incident not found: {incident_id}")
        assert_incident_transition(inc.status, IncidentStatus.RESOLVED)
        return self.store.save_incident(replace(inc, status=IncidentStatus.RESOLVED.value, updated_at=utc_now()))
