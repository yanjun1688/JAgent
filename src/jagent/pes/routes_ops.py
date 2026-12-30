"""Ops 运维中心 HTTP 路由。"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, FastAPI, HTTPException
from pydantic import BaseModel


class ServiceIn(BaseModel):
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


class TriggerRunbookIn(BaseModel):
    service_id: str
    runbook_id: str
    params: dict[str, Any] = {}


class OpsDecisionIn(BaseModel):
    decision: str
    comment: str = ""


class IncidentIn(BaseModel):
    service_id: str
    title: str
    severity: str = "warn"


class RemediateIn(BaseModel):
    override_runbook: dict[str, Any] | None = None


def _register_service_routes(router: APIRouter, app: Any) -> None:
    @router.get("/api/ops/services")
    def list_services() -> dict[str, Any]:
        return {"services": [s.to_dict() for s in app.ops_store.list_services()]}

    @router.post("/api/ops/services")
    def create_service(payload: ServiceIn) -> dict[str, Any]:
        try:
            svc = app.ops_store.create_service(**payload.model_dump())
            return dict(svc.to_dict())
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.put("/api/ops/services/{service_id}")
    def update_service(service_id: str, payload: ServiceIn) -> dict[str, Any]:
        try:
            return dict(app.ops_store.update_service(service_id, payload.model_dump()).to_dict())
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.delete("/api/ops/services/{service_id}")
    def delete_service(service_id: str) -> dict[str, Any]:
        if not app.ops_store.delete_service(service_id):
            raise HTTPException(status_code=404, detail="service not found")
        return {"ok": True}


def _register_execution_routes(router: APIRouter, app: Any) -> None:
    @router.get("/api/ops/runbooks")
    def list_runbooks() -> dict[str, Any]:
        return {"runbooks": app.runbook_engine.list_specs()}

    @router.get("/api/ops/executions")
    def list_executions(service_id: str = "") -> dict[str, Any]:
        return {"executions": [e.to_dict() for e in app.ops_store.list_executions(service_id=service_id)]}

    @router.post("/api/ops/executions")
    def trigger_execution(payload: TriggerRunbookIn) -> dict[str, Any]:
        try:
            ex = app.runbook_engine.trigger(payload.service_id, payload.runbook_id, payload.params)
            return dict(ex.to_dict())
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.get("/api/ops/executions/{exec_id}")
    def get_execution(exec_id: str) -> dict[str, Any]:
        ex = app.ops_store.get_execution(exec_id)
        if ex is None:
            raise HTTPException(status_code=404, detail="execution not found")
        return dict(ex.to_dict())

    @router.post("/api/ops/executions/{exec_id}/decision")
    def decide_execution(exec_id: str, payload: OpsDecisionIn) -> dict[str, Any]:
        try:
            ex = app.runbook_engine.decide(exec_id, decision=payload.decision, comment=payload.comment)
            return dict(ex.to_dict())
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc


def _register_monitor_routes(router: APIRouter, app: Any) -> None:
    @router.get("/api/ops/overview")
    def get_overview() -> dict[str, Any]:
        return dict(app.proactive_monitor.build_overview())

    @router.post("/api/ops/services/{service_id}/inspect")
    def inspect_service(service_id: str) -> dict[str, Any]:
        try:
            return dict(app.proactive_monitor.inspect_service(service_id))
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @router.post("/api/ops/services/{service_id}/drift")
    def check_drift(service_id: str) -> dict[str, Any]:
        try:
            return dict(app.proactive_monitor.check_schema_drift(service_id))
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.get("/api/ops/services/{service_id}/signals")
    def list_service_signals(service_id: str, limit: int = 50) -> dict[str, Any]:
        return {"signals": [s.to_dict() for s in app.ops_store.list_signals(service_id=service_id, limit=limit)]}


def _register_incident_crud_routes(router: APIRouter, app: Any) -> None:
    @router.get("/api/ops/incidents")
    def list_incidents(service_id: str = "") -> dict[str, Any]:
        return {"incidents": [i.to_dict() for i in app.ops_store.list_incidents(service_id=service_id)]}

    @router.post("/api/ops/incidents")
    def create_incident(payload: IncidentIn) -> dict[str, Any]:
        try:
            return dict(
                app.incident_engine.create_incident(
                    payload.service_id, title=payload.title, severity=payload.severity
                ).to_dict()
            )
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.get("/api/ops/incidents/{incident_id}")
    def get_incident(incident_id: str) -> dict[str, Any]:
        inc = app.ops_store.get_incident(incident_id)
        if inc is None:
            raise HTTPException(status_code=404, detail="incident not found")
        return dict(inc.to_dict())

    @router.delete("/api/ops/incidents/{incident_id}")
    def delete_incident(incident_id: str) -> dict[str, Any]:
        if not app.ops_store.delete_incident(incident_id):
            raise HTTPException(status_code=404, detail="incident not found")
        return {"ok": True}


def _register_incident_action_routes(router: APIRouter, app: Any) -> None:
    @router.post("/api/ops/incidents/{incident_id}/investigate")
    def investigate_incident(incident_id: str) -> dict[str, Any]:
        try:
            return dict(app.incident_engine.investigate(incident_id).to_dict())
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    @router.post("/api/ops/incidents/{incident_id}/remediate")
    def remediate_incident(incident_id: str, payload: RemediateIn | None = None) -> dict[str, Any]:
        try:
            override = payload.override_runbook if payload else None
            return dict(app.incident_engine.remediate(incident_id, override_runbook=override).to_dict())
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.post("/api/ops/incidents/{incident_id}/resolve")
    def resolve_incident(incident_id: str) -> dict[str, Any]:
        try:
            return dict(app.incident_engine.resolve(incident_id).to_dict())
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc


def register_ops_routes(api: FastAPI, app: Any) -> None:
    """注册运维中心路由。"""
    router = APIRouter(tags=["ops"])
    _register_service_routes(router, app)
    _register_execution_routes(router, app)
    _register_monitor_routes(router, app)
    _register_incident_crud_routes(router, app)
    _register_incident_action_routes(router, app)
    api.include_router(router)
