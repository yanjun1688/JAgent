"""确定性 Runbook 引擎：版本化运维操作、参数白名单、风险分级审批与 EventStore 审计。"""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from dataclasses import replace
from pathlib import Path
from typing import Any

from ..contracts import EventType, digest_of
from ..harness.store import EventStore
from ..harness.writer import Writer
from .models import (
    ExecutionStatus,
    RiskLevel,
    RunbookExecution,
    RunbookSpec,
    ServiceRecord,
    SignalEvent,
    utc_now,
)
from .ports import OpsRuntimePort, TelemetryProbePort
from .store import OpsStore

_ALLOWED_CONTAINER_COMMANDS: dict[str, tuple[str, ...]] = {
    "migrate": ("python", "manage.py", "migrate", "--noinput"),
    "seed_demo": ("python", "manage.py", "seed_demo"),
    "check": ("python", "manage.py", "check"),
}

BUILTIN_RUNBOOKS: dict[str, RunbookSpec] = {
    "health_check": RunbookSpec(
        runbook_id="health_check",
        version="1.0",
        title="健康探活与容器状态检查",
        description="只读检查 Docker 容器状态与 /healthz 端点。",
        risk_level=RiskLevel.LOW,
        impact_summary="只读探活，不改变服务状态。",
    ),
    "collect_logs": RunbookSpec(
        runbook_id="collect_logs",
        version="1.0",
        title="采集容器运行日志",
        description="拉取最近 N 行容器标准输出与错误日志。",
        risk_level=RiskLevel.LOW,
        impact_summary="只读采集日志，无业务影响。",
    ),
    "deploy_compose": RunbookSpec(
        runbook_id="deploy_compose",
        version="1.0",
        title="构建并启动 Docker Compose 服务",
        description="执行 docker compose up -d (--build) 部署或更新服务。",
        risk_level=RiskLevel.MEDIUM,
        rollback_runbook_id="stop_service",
        impact_summary="将构建/拉起容器并占用宿主机端口。",
    ),
    "restart_service": RunbookSpec(
        runbook_id="restart_service",
        version="1.0",
        title="重启服务容器",
        description="执行 docker compose restart 重启目标容器。",
        risk_level=RiskLevel.MEDIUM,
        rollback_runbook_id="health_check",
        impact_summary="重启期间服务短暂不可用（数秒）。",
    ),
    "stop_service": RunbookSpec(
        runbook_id="stop_service",
        version="1.0",
        title="停止服务容器",
        description="执行 docker compose down 停止并移除容器（保留数据卷）。",
        risk_level=RiskLevel.HIGH,
        rollback_runbook_id="deploy_compose",
        impact_summary="服务将完全下线，外部请求全部失败。",
    ),
    "reset_compose": RunbookSpec(
        runbook_id="reset_compose",
        version="1.0",
        title="重置服务与数据卷",
        description="执行 docker compose down -v 并重新构建启动。",
        risk_level=RiskLevel.HIGH,
        rollback_runbook_id="deploy_compose",
        impact_summary="会清理挂载卷数据并重建容器，高危不可逆操作。",
    ),
    "exec_container_cmd": RunbookSpec(
        runbook_id="exec_container_cmd",
        version="1.0",
        title="容器内执行白名单维护命令",
        description="在运行中容器内执行预定义白名单命令（migrate / seed_demo / check）。",
        risk_level=RiskLevel.HIGH,
        rollback_runbook_id="collect_logs",
        impact_summary="会修改容器内应用或数据库状态，仅允许白名单命令。",
    ),
}


def _validate_params(runbook_id: str, params: Mapping[str, Any]) -> dict[str, Any]:
    clean = dict(params)
    if runbook_id == "collect_logs":
        clean["tail"] = max(1, min(500, int(clean.get("tail") or 80)))
    elif runbook_id == "deploy_compose":
        clean["build"] = bool(clean.get("build", True))
    elif runbook_id == "exec_container_cmd":
        cmd_key = str(clean.get("command") or "").strip()
        if cmd_key not in _ALLOWED_CONTAINER_COMMANDS:
            raise ValueError(f"命令不在白名单内，允许值: {sorted(_ALLOWED_CONTAINER_COMMANDS)}")
        clean["service"] = str(clean.get("service") or "api").strip() or "api"
        clean["command"] = cmd_key
    return clean


class RunbookEngine:
    """确定性 Runbook 执行引擎（参数校验 + 风险分级审批 + 审计事件落盘）。"""

    def __init__(
        self,
        *,
        store: OpsStore,
        runtime: OpsRuntimePort,
        telemetry: TelemetryProbePort,
        event_store: EventStore | None = None,
        local_runtime: OpsRuntimePort | None = None,
    ) -> None:
        self.store = store
        self.runtime = runtime
        self.telemetry = telemetry
        self.event_store = event_store
        self.local_runtime = local_runtime

    def _runtime_for(self, svc: ServiceRecord) -> OpsRuntimePort:
        if svc.runtime_mode == "local_process" and self.local_runtime is not None:
            return self.local_runtime
        return self.runtime

    def list_specs(self) -> list[dict[str, Any]]:
        return [spec.to_dict() for spec in BUILTIN_RUNBOOKS.values()]

    def trigger(self, service_id: str, runbook_id: str, params: Mapping[str, Any] | None = None) -> RunbookExecution:
        svc = self.store.get_service(service_id)
        if svc is None:
            raise KeyError(f"service not found: {service_id}")
        spec = BUILTIN_RUNBOOKS.get(runbook_id)
        if spec is None:
            raise ValueError(f"未知 Runbook: {runbook_id}")
        clean_params = _validate_params(runbook_id, params or {})
        now = utc_now()
        ex = RunbookExecution(
            exec_id=f"rb_{uuid.uuid4().hex[:10]}",
            service_id=service_id,
            runbook_id=runbook_id,
            version=spec.version,
            risk_level=spec.risk_level.value,
            status=ExecutionStatus.PENDING_APPROVAL.value,
            params=clean_params,
            rollback_runbook_id=spec.rollback_runbook_id,
            impact_summary=spec.impact_summary,
            created_at=now,
            updated_at=now,
        )
        self.store.save_execution(ex)
        plan_obj = {"version": 1, "steps": [{"id": runbook_id, "tool": f"ops.{runbook_id}", "args": clean_params}]}
        self._audit(ex, EventType.RUN_STARTED, {"kind": "ops_runbook", "env": {"service_id": service_id}})
        self._audit(
            ex,
            EventType.PLAN_FROZEN,
            {"plan": plan_obj, "plan_hash": digest_of(plan_obj), "version": 1, "risk_level": spec.risk_level.value},
        )
        if spec.risk_level == RiskLevel.LOW:
            return self._execute(svc, ex)
        self._audit(
            ex,
            EventType.APPROVAL_REQUESTED,
            {
                "step_id": runbook_id,
                "token": ex.exec_id,
                "payload_hash": digest_of(clean_params),
                "expires_at": "never",
                "impact": spec.impact_summary,
            },
        )
        return ex

    def decide(self, exec_id: str, *, decision: str, comment: str = "") -> RunbookExecution:
        ex = self.store.get_execution(exec_id)
        if ex is None:
            raise KeyError(f"execution not found: {exec_id}")
        if ex.status != ExecutionStatus.PENDING_APPROVAL.value:
            raise ValueError(f"执行单当前状态不可审批: {ex.status}")
        svc = self.store.get_service(ex.service_id)
        if svc is None:
            raise KeyError(f"service not found: {ex.service_id}")
        norm = decision.strip().lower()
        if norm not in ("approve", "reject"):
            raise ValueError("decision 仅支持 approve 或 reject")
        self._audit(ex, EventType.APPROVAL_RECEIVED, {"token": exec_id, "decision": norm, "comment": comment})
        if norm == "reject":
            rejected = replace(
                ex,
                status=ExecutionStatus.REJECTED.value,
                approval_comment=comment,
                updated_at=utc_now(),
            )
            self._audit(rejected, EventType.RUN_CANCELLED, {"reason": comment or "rejected"})
            return self.store.save_execution(rejected)
        return self._execute(svc, replace(ex, approval_comment=comment))

    def _execute(self, svc: ServiceRecord, ex: RunbookExecution) -> RunbookExecution:
        running = self.store.save_execution(replace(ex, status=ExecutionStatus.RUNNING.value, updated_at=utc_now()))
        self._audit(
            running, EventType.STEP_STARTED, {"step_id": ex.runbook_id, "attempt": 1, "idempotency_key": ex.exec_id}
        )
        ok, output, error = self._dispatch_runbook(svc, ex.runbook_id, ex.params)
        status = ExecutionStatus.SUCCEEDED.value if ok else ExecutionStatus.FAILED.value
        done = replace(running, status=status, output=output, error=error, updated_at=utc_now())
        self.store.save_execution(done)
        self._audit(done, EventType.STEP_FINISHED, {"step_id": ex.runbook_id, "status": status, "artifact_refs": []})
        if ok:
            self._audit(done, EventType.RUN_COMPLETED, {"result": {"status": status, "runbook_id": ex.runbook_id}})
        else:
            self._audit(done, EventType.RUN_FAILED, {"reason": error or "runbook failed"})
        self.store.append_signal(
            SignalEvent(
                signal_id=f"sig_{uuid.uuid4().hex[:10]}",
                service_id=svc.service_id,
                source="runbook",
                severity="info" if ok else "critical",
                summary=f"Runbook {ex.runbook_id} {status}",
                details={"exec_id": ex.exec_id, "error": error},
                ts=utc_now(),
            )
        )
        return done

    def _dispatch_runbook(
        self, svc: ServiceRecord, runbook_id: str, params: Mapping[str, Any]
    ) -> tuple[bool, dict[str, Any], str]:
        ws = Path(svc.workspace_path)
        rt = self._runtime_for(svc)
        if runbook_id == "health_check":
            ps = rt.container_status(ws, svc.compose_file)
            probe = self.telemetry.probe_http(svc.health_url) if svc.health_url else {"ok": True, "skipped": True}
            ok = ps.ok and bool(probe.get("ok", False))
            err = "" if ok else (ps.stderr or f"health probe failed: {probe.get('status_code')}")
            return ok, {"containers": ps.to_dict(), "http_probe": probe}, err
        if runbook_id == "collect_logs":
            logs = rt.container_logs(ws, svc.compose_file, tail=int(params.get("tail") or 80))
            return logs.ok, {"logs": logs.to_dict()}, logs.stderr
        if runbook_id == "deploy_compose":
            res = rt.compose_up(ws, svc.compose_file, build=bool(params.get("build", True)))
            return res.ok, {"runtime": res.to_dict()}, res.stderr
        if runbook_id == "restart_service":
            res = rt.compose_restart(ws, svc.compose_file, service=str(params.get("service") or ""))
            return res.ok, {"runtime": res.to_dict()}, res.stderr
        if runbook_id == "stop_service":
            res = rt.compose_down(ws, svc.compose_file, volumes=False)
            return res.ok, {"runtime": res.to_dict()}, res.stderr
        if runbook_id == "reset_compose":
            down = rt.compose_down(ws, svc.compose_file, volumes=True)
            if not down.ok:
                return False, {"down": down.to_dict()}, down.stderr
            up = rt.compose_up(ws, svc.compose_file, build=True)
            return up.ok, {"down": down.to_dict(), "up": up.to_dict()}, up.stderr
        cmd = _ALLOWED_CONTAINER_COMMANDS[str(params["command"])]
        res = rt.exec_in_container(ws, svc.compose_file, service=str(params["service"]), cmd=cmd)
        return res.ok, {"runtime": res.to_dict()}, res.stderr

    def _audit(self, ex: RunbookExecution, event_type: EventType, payload: dict[str, Any]) -> None:
        if self.event_store is None:
            return
        run_id = f"ops_{ex.exec_id}"
        existing = self.event_store.read(run_id=run_id)
        writer = (
            Writer.from_events(self.event_store, existing)
            if existing
            else Writer(self.event_store, f"ops:{ex.service_id}")
        )
        writer.emit(event_type, payload, run_id=run_id, step_id=ex.runbook_id)
