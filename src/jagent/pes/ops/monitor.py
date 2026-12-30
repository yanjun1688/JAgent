"""前瞻巡检、异常趋势预测与 OpenAPI 契约漂移监控。"""

from __future__ import annotations

import uuid
from pathlib import Path
from typing import Any

import httpx

from ..api_studio import ApiProjectStore, parse_openapi_spec
from .models import ExecutionStatus, IncidentStatus, SignalEvent, utc_now
from .ports import OpsRuntimePort, TelemetryProbePort
from .store import OpsStore
from .telemetry import diff_openapi_operations


class ProactiveMonitor:
    """周期/按需服务巡检、延迟异常预测、契约漂移对比与首页总览聚合。"""

    def __init__(
        self,
        *,
        store: OpsStore,
        runtime: OpsRuntimePort,
        telemetry: TelemetryProbePort,
        projects: ApiProjectStore | None = None,
        local_runtime: OpsRuntimePort | None = None,
    ) -> None:
        self.store = store
        self.runtime = runtime
        self.telemetry = telemetry
        self.projects = projects
        self.local_runtime = local_runtime

    def inspect_service(self, service_id: str) -> dict[str, Any]:
        svc = self.store.get_service(service_id)
        if svc is None:
            raise KeyError(f"service not found: {service_id}")
        rt = (
            self.local_runtime
            if (svc.runtime_mode == "local_process" and self.local_runtime is not None)
            else self.runtime
        )
        ps = rt.container_status(Path(svc.workspace_path), svc.compose_file)
        probe = self.telemetry.probe_http(svc.health_url) if svc.health_url else {"ok": True, "latency_ms": 0}
        healthy = bool(ps.ok and probe.get("ok", False))
        latency = float(probe.get("latency_ms") or 0.0)
        sev = "info" if healthy else "critical"
        if healthy and latency > svc.sla_latency_ms:
            sev = "warn"
        self.store.append_signal(
            SignalEvent(
                signal_id=f"sig_{uuid.uuid4().hex[:10]}",
                service_id=service_id,
                source="http_probe",
                severity=sev,
                summary=f"探活 {'OK' if healthy else 'FAIL'} ({probe.get('status_code', 0)}, {int(latency)}ms)",
                metric_value=latency,
                details={"containers_ok": ps.ok, "probe": probe},
                ts=utc_now(),
            )
        )
        forecast = self.forecast_anomalies(service_id)
        return {
            "service_id": service_id,
            "healthy": healthy,
            "containers_ok": ps.ok,
            "probe": probe,
            "forecast": forecast,
        }

    def forecast_anomalies(self, service_id: str) -> dict[str, Any]:
        svc = self.store.get_service(service_id)
        if svc is None:
            raise KeyError(f"service not found: {service_id}")
        probes = [
            s
            for s in self.store.list_signals(service_id=service_id, limit=20)
            if s.source == "http_probe" and s.metric_value is not None
        ]
        probes_asc = list(reversed(probes))
        values = [float(s.metric_value) for s in probes_asc if s.metric_value is not None]
        rising = len(values) >= 3 and values[-1] > values[-2] > values[-3]
        breach = bool(values and values[-1] > svc.sla_latency_ms)
        fail_count = sum(1 for s in probes_asc[-5:] if s.severity == "critical")
        at_risk = breach or (rising and values[-1] > svc.sla_latency_ms * 0.8) or fail_count >= 2
        reason = (
            "延迟持续攀升或超出 SLA 阈值" if (rising or breach) else ("近期探活多次失败" if fail_count >= 2 else "正常")
        )
        return {
            "service_id": service_id,
            "at_risk": at_risk,
            "recent_latencies_ms": values[-5:],
            "sla_latency_ms": svc.sla_latency_ms,
            "reason": reason,
        }

    def check_schema_drift(self, service_id: str) -> dict[str, Any]:
        svc = self.store.get_service(service_id)
        if svc is None:
            raise KeyError(f"service not found: {service_id}")
        if not svc.openapi_url:
            raise ValueError("服务未配置 openapi_url")
        try:
            raw_live = self.telemetry.fetch_schema(svc.openapi_url)
            live_ops = parse_openapi_spec(raw_live).get("operations") or []
        except (httpx.HTTPError, OSError, ValueError) as exc:
            raise ValueError(f"无法拉取线上 OpenAPI 契约（请确认服务已启动）: {exc}") from exc
        baseline_ops: list[dict[str, Any]] = []
        if svc.api_project_id and self.projects is not None:
            proj = self.projects.get_project(svc.api_project_id)
            if proj is not None:
                baseline_ops = list(proj.get("operations") or [])
        diff = diff_openapi_operations(baseline_ops, live_ops)
        if diff["has_drift"]:
            self.store.append_signal(
                SignalEvent(
                    signal_id=f"sig_{uuid.uuid4().hex[:10]}",
                    service_id=service_id,
                    source="schema_drift",
                    severity="warn",
                    summary=f"OpenAPI 契约漂移：新增 {len(diff['added'])}，移除 {len(diff['removed'])}",
                    details=diff,
                    ts=utc_now(),
                )
            )
        return {"service_id": service_id, **diff}

    def build_overview(self) -> dict[str, Any]:
        services = self.store.list_services()
        executions = self.store.list_executions()
        incidents = self.store.list_incidents()
        pending_approvals = [e.to_dict() for e in executions if e.status == ExecutionStatus.PENDING_APPROVAL.value]
        active_incidents = [i.to_dict() for i in incidents if i.status != IncidentStatus.RESOLVED.value]
        recent_api_signals = [s.to_dict() for s in self.store.list_signals(limit=30) if s.source == "api_test"][:5]
        return {
            "services_total": len(services),
            "pending_approvals_count": len(pending_approvals),
            "active_incidents_count": len(active_incidents),
            "services": [s.to_dict() for s in services],
            "pending_approvals": pending_approvals,
            "active_incidents": active_incidents,
            "recent_api_signals": recent_api_signals,
        }
