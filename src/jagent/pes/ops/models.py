"""Ops 领域模型与状态机不变量。"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any


def utc_now() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


class RiskLevel(StrEnum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"


class ExecutionStatus(StrEnum):
    PENDING_APPROVAL = "pending_approval"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    REJECTED = "rejected"


class IncidentStatus(StrEnum):
    OPEN = "open"
    INVESTIGATING = "investigating"
    AWAITING_APPROVAL = "awaiting_approval"
    MITIGATED = "mitigated"
    RESOLVED = "resolved"


_INCIDENT_TRANSITIONS: dict[IncidentStatus, frozenset[IncidentStatus]] = {
    IncidentStatus.OPEN: frozenset({IncidentStatus.INVESTIGATING, IncidentStatus.RESOLVED}),
    IncidentStatus.INVESTIGATING: frozenset(
        {IncidentStatus.AWAITING_APPROVAL, IncidentStatus.MITIGATED, IncidentStatus.RESOLVED}
    ),
    IncidentStatus.AWAITING_APPROVAL: frozenset(
        {IncidentStatus.MITIGATED, IncidentStatus.RESOLVED, IncidentStatus.INVESTIGATING}
    ),
    IncidentStatus.MITIGATED: frozenset({IncidentStatus.RESOLVED, IncidentStatus.INVESTIGATING}),
    IncidentStatus.RESOLVED: frozenset({IncidentStatus.INVESTIGATING}),
}


def assert_incident_transition(current: IncidentStatus | str, target: IncidentStatus | str) -> None:
    """确定性状态机守卫：拒绝非法 Incident 状态迁移。"""
    cur = IncidentStatus(current)
    nxt = IncidentStatus(target)
    if nxt != cur and nxt not in _INCIDENT_TRANSITIONS[cur]:
        raise ValueError(f"非法状态迁移: {cur.value} -> {nxt.value}")


@dataclass(frozen=True)
class ServiceRecord:
    service_id: str
    name: str
    workspace_path: str
    compose_file: str = "docker-compose.yml"
    base_url: str = ""
    health_url: str = ""
    openapi_url: str = ""
    api_project_id: str = ""
    sla_latency_ms: int = 1000
    runtime_mode: str = "docker"
    port: int = 8100
    created_at: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any]) -> ServiceRecord:
        return cls(
            service_id=str(raw.get("service_id") or ""),
            name=str(raw.get("name") or ""),
            workspace_path=str(raw.get("workspace_path") or ""),
            compose_file=str(raw.get("compose_file") or "docker-compose.yml"),
            base_url=str(raw.get("base_url") or ""),
            health_url=str(raw.get("health_url") or ""),
            openapi_url=str(raw.get("openapi_url") or ""),
            api_project_id=str(raw.get("api_project_id") or ""),
            sla_latency_ms=int(raw.get("sla_latency_ms") or 1000),
            runtime_mode=str(raw.get("runtime_mode") or "docker"),
            port=int(raw.get("port") or 8100),
            created_at=str(raw.get("created_at") or ""),
        )


@dataclass(frozen=True)
class RunbookSpec:
    runbook_id: str
    version: str
    title: str
    description: str
    risk_level: RiskLevel
    rollback_runbook_id: str = ""
    impact_summary: str = ""

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["risk_level"] = self.risk_level.value
        return data


@dataclass(frozen=True)
class RunbookExecution:
    exec_id: str
    service_id: str
    runbook_id: str
    version: str
    risk_level: str
    status: str
    params: dict[str, Any] = field(default_factory=dict)
    rollback_runbook_id: str = ""
    impact_summary: str = ""
    approval_comment: str = ""
    output: dict[str, Any] = field(default_factory=dict)
    error: str = ""
    created_at: str = ""
    updated_at: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any]) -> RunbookExecution:
        return cls(
            exec_id=str(raw.get("exec_id") or ""),
            service_id=str(raw.get("service_id") or ""),
            runbook_id=str(raw.get("runbook_id") or ""),
            version=str(raw.get("version") or "1.0"),
            risk_level=str(raw.get("risk_level") or RiskLevel.LOW.value),
            status=str(raw.get("status") or ExecutionStatus.PENDING_APPROVAL.value),
            params=dict(raw.get("params") or {}),
            rollback_runbook_id=str(raw.get("rollback_runbook_id") or ""),
            impact_summary=str(raw.get("impact_summary") or ""),
            approval_comment=str(raw.get("approval_comment") or ""),
            output=dict(raw.get("output") or {}),
            error=str(raw.get("error") or ""),
            created_at=str(raw.get("created_at") or ""),
            updated_at=str(raw.get("updated_at") or ""),
        )


@dataclass(frozen=True)
class SignalEvent:
    signal_id: str
    service_id: str
    source: str
    severity: str
    summary: str
    metric_value: float | None = None
    details: dict[str, Any] = field(default_factory=dict)
    ts: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any]) -> SignalEvent:
        mv = raw.get("metric_value")
        return cls(
            signal_id=str(raw.get("signal_id") or ""),
            service_id=str(raw.get("service_id") or ""),
            source=str(raw.get("source") or ""),
            severity=str(raw.get("severity") or "info"),
            summary=str(raw.get("summary") or ""),
            metric_value=float(mv) if mv is not None else None,
            details=dict(raw.get("details") or {}),
            ts=str(raw.get("ts") or ""),
        )


@dataclass(frozen=True)
class RootCauseHypothesis:
    rank: int
    cause: str
    confidence: float
    evidence: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any]) -> RootCauseHypothesis:
        return cls(
            rank=int(raw.get("rank") or 1),
            cause=str(raw.get("cause") or ""),
            confidence=float(raw.get("confidence") or 0.5),
            evidence=str(raw.get("evidence") or ""),
        )


@dataclass(frozen=True)
class IncidentRecord:
    incident_id: str
    service_id: str
    title: str
    severity: str
    status: str
    analysis_mode: str = "pending"
    evidence_timeline: list[dict[str, Any]] = field(default_factory=list)
    root_causes: list[dict[str, Any]] = field(default_factory=list)
    blast_radius: str = ""
    plain_summary: str = ""
    proposed_runbook: dict[str, Any] = field(default_factory=dict)
    remediation_exec_id: str = ""
    created_at: str = ""
    updated_at: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any]) -> IncidentRecord:
        return cls(
            incident_id=str(raw.get("incident_id") or ""),
            service_id=str(raw.get("service_id") or ""),
            title=str(raw.get("title") or ""),
            severity=str(raw.get("severity") or "warn"),
            status=str(raw.get("status") or IncidentStatus.OPEN.value),
            analysis_mode=str(raw.get("analysis_mode") or "pending"),
            evidence_timeline=[dict(x) for x in (raw.get("evidence_timeline") or ())],
            root_causes=[dict(x) for x in (raw.get("root_causes") or ())],
            blast_radius=str(raw.get("blast_radius") or ""),
            plain_summary=str(raw.get("plain_summary") or ""),
            proposed_runbook=dict(raw.get("proposed_runbook") or {}),
            remediation_exec_id=str(raw.get("remediation_exec_id") or ""),
            created_at=str(raw.get("created_at") or ""),
            updated_at=str(raw.get("updated_at") or ""),
        )
