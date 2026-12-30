"""Ops 持久化存储：线程安全、原子写盘（Service / Execution / Signal / Incident）。"""

from __future__ import annotations

import json
import os
import threading
import uuid
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from .docker_adapter import validate_compose_path
from .local_adapter import validate_local_workspace
from .models import (
    IncidentRecord,
    RunbookExecution,
    ServiceRecord,
    SignalEvent,
    utc_now,
)

_MAX_SIGNALS = 500


class OpsStore:
    """集中管理服务目录、Runbook 执行记录、信号事件与故障单。"""

    def __init__(self, root: str | Path) -> None:
        self.root = Path(root)
        self._lock = threading.Lock()

    def _read_list(self, filename: str) -> list[dict[str, Any]]:
        path = self.root / filename
        if not path.is_file():
            return []
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return []
        return [dict(item) for item in raw if isinstance(item, Mapping)] if isinstance(raw, list) else []

    def _write_list(self, filename: str, items: list[dict[str, Any]]) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        path = self.root / filename
        tmp = self.root / f".{filename}.{uuid.uuid4().hex}.tmp"
        tmp.write_text(json.dumps(items, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, path)

    def list_services(self) -> list[ServiceRecord]:
        with self._lock:
            return [ServiceRecord.from_dict(x) for x in self._read_list("services.json")]

    def get_service(self, service_id: str) -> ServiceRecord | None:
        for item in self.list_services():
            if item.service_id == service_id:
                return item
        return None

    def create_service(
        self,
        *,
        name: str,
        workspace_path: str,
        compose_file: str = "docker-compose.yml",
        **extra: Any,
    ) -> ServiceRecord:
        clean_name = name.strip()
        if not clean_name:
            raise ValueError("服务名称不能为空")
        ws = Path(workspace_path.strip())
        mode = str(extra.get("runtime_mode") or "docker").strip().lower()
        if mode not in ("docker", "local_process"):
            raise ValueError("runtime_mode 仅支持 docker 或 local_process")
        if mode == "docker":
            validate_compose_path(ws, compose_file)
        else:
            validate_local_workspace(ws)
        with self._lock:
            items = self._read_list("services.json")
            if any(str(x.get("name") or "").lower() == clean_name.lower() for x in items):
                raise ValueError(f"服务名已存在: {clean_name}")
            rec = ServiceRecord(
                service_id=f"svc_{uuid.uuid4().hex[:10]}",
                name=clean_name,
                workspace_path=str(ws.resolve()),
                compose_file=compose_file.strip() or "docker-compose.yml",
                base_url=str(extra.get("base_url") or "").strip().rstrip("/"),
                health_url=str(extra.get("health_url") or "").strip(),
                openapi_url=str(extra.get("openapi_url") or "").strip(),
                api_project_id=str(extra.get("api_project_id") or "").strip(),
                sla_latency_ms=max(50, int(extra.get("sla_latency_ms") or 1000)),
                runtime_mode=mode,
                port=max(1, int(extra.get("port") or 8100)),
                created_at=utc_now(),
            )
            items.append(rec.to_dict())
            self._write_list("services.json", items)
            return rec

    def update_service(self, service_id: str, patch: Mapping[str, Any]) -> ServiceRecord:
        with self._lock:
            items = self._read_list("services.json")
            for idx, raw in enumerate(items):
                if raw.get("service_id") != service_id:
                    continue
                merged = {**raw, **{k: v for k, v in patch.items() if k != "service_id"}}
                mode = str(merged.get("runtime_mode") or "docker").strip().lower()
                if mode == "docker":
                    validate_compose_path(Path(str(merged["workspace_path"])), str(merged.get("compose_file") or ""))
                else:
                    validate_local_workspace(Path(str(merged["workspace_path"])))
                rec = ServiceRecord.from_dict(merged)
                items[idx] = rec.to_dict()
                self._write_list("services.json", items)
                return rec
            raise KeyError(f"service not found: {service_id}")

    def delete_service(self, service_id: str) -> bool:
        with self._lock:
            items = self._read_list("services.json")
            kept = [x for x in items if x.get("service_id") != service_id]
            if len(kept) == len(items):
                return False
            self._write_list("services.json", kept)
            return True

    def list_executions(self, *, service_id: str = "") -> list[RunbookExecution]:
        with self._lock:
            rows = [RunbookExecution.from_dict(x) for x in self._read_list("executions.json")]
        if service_id:
            rows = [r for r in rows if r.service_id == service_id]
        return list(reversed(rows))

    def get_execution(self, exec_id: str) -> RunbookExecution | None:
        for item in self.list_executions():
            if item.exec_id == exec_id:
                return item
        return None

    def save_execution(self, execution: RunbookExecution) -> RunbookExecution:
        with self._lock:
            items = self._read_list("executions.json")
            for idx, raw in enumerate(items):
                if raw.get("exec_id") == execution.exec_id:
                    items[idx] = execution.to_dict()
                    self._write_list("executions.json", items)
                    return execution
            items.append(execution.to_dict())
            self._write_list("executions.json", items)
            return execution

    def append_signal(self, signal: SignalEvent) -> SignalEvent:
        with self._lock:
            items = self._read_list("signals.json")
            items.append(signal.to_dict())
            if len(items) > _MAX_SIGNALS:
                items = items[-_MAX_SIGNALS:]
            self._write_list("signals.json", items)
            return signal

    def list_signals(self, *, service_id: str = "", limit: int = 100) -> list[SignalEvent]:
        with self._lock:
            rows = [SignalEvent.from_dict(x) for x in self._read_list("signals.json")]
        if service_id:
            rows = [r for r in rows if r.service_id == service_id]
        return list(reversed(rows[-max(1, limit) :]))

    def list_incidents(self, *, service_id: str = "") -> list[IncidentRecord]:
        with self._lock:
            rows = [IncidentRecord.from_dict(x) for x in self._read_list("incidents.json")]
        if service_id:
            rows = [r for r in rows if r.service_id == service_id]
        return list(reversed(rows))

    def get_incident(self, incident_id: str) -> IncidentRecord | None:
        for item in self.list_incidents():
            if item.incident_id == incident_id:
                return item
        return None

    def save_incident(self, incident: IncidentRecord) -> IncidentRecord:
        with self._lock:
            items = self._read_list("incidents.json")
            for idx, raw in enumerate(items):
                if raw.get("incident_id") == incident.incident_id:
                    items[idx] = incident.to_dict()
                    self._write_list("incidents.json", items)
                    return incident
            items.append(incident.to_dict())
            self._write_list("incidents.json", items)
            return incident

    def delete_incident(self, incident_id: str) -> bool:
        with self._lock:
            items = self._read_list("incidents.json")
            kept = [x for x in items if x.get("incident_id") != incident_id]
            if len(kept) == len(items):
                return False
            self._write_list("incidents.json", kept)
            return True
