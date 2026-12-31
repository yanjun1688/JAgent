"""BYO-LLM 模型中心与 API Studio HTTP 路由。"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from fastapi import APIRouter, FastAPI, HTTPException
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel

from .api_studio import (
    ApiProjectStore,
    fetch_spec_from_url,
    generate_flow_cases,
    generate_test_cases,
    parse_openapi_spec,
    run_compliance_audit,
)
from .api_studio_runner import ApiStudioRunner, build_execution_plan, diagnose_run, render_verification_report


class LlmProviderIn(BaseModel):
    id: str = ""
    name: str = ""
    provider_type: str = "custom"
    base_url: str
    api_key: str = ""
    model: str
    max_tokens: int = 4096
    timeout_s: float = 120.0
    tiered_thinking: bool = True
    is_default: bool = False


class StudioProjectIn(BaseModel):
    name: str
    base_url: str = ""
    credential_id: str = ""
    service_id: str = ""


class ImportSpecIn(BaseModel):
    mode: str = "paste"  # paste | url | local_path
    content: str = ""
    url: str = ""
    path: str = ""


class GenerateCasesIn(BaseModel):
    operation_ids: list[str] = []
    categories: list[str] = ["positive", "negative", "boundary", "security"]
    custom_instructions: str = ""


class GenerateFlowIn(BaseModel):
    goal: str = ""


class SaveCasesIn(BaseModel):
    cases: list[dict[str, Any]]


class PlanOrRunIn(BaseModel):
    base_url: str = ""
    credential_id: str = ""
    require_write_approval: bool = True
    cases: list[dict[str, Any]] | None = None


class RunDecisionIn(BaseModel):
    decision: str


class ForkRunIn(BaseModel):
    from_step_index: int
    overrides: dict[str, Any] = {}


def _require_project(projects: ApiProjectStore, project_id: str) -> dict[str, Any]:
    proj = projects.get_project(project_id)
    if proj is None:
        raise HTTPException(status_code=404, detail="project not found")
    return proj


def _load_spec_text(payload: ImportSpecIn) -> str:
    mode = payload.mode.strip().lower()
    if mode == "url":
        return fetch_spec_from_url(payload.url)
    if mode == "local_path":
        p = Path(payload.path.strip())
        if not p.is_file():
            raise ValueError(f"找不到本地文件：{p}")
        return p.read_text(encoding="utf-8")
    return payload.content


def _register_llm_routes(router: APIRouter, app: Any) -> None:
    @router.get("/api/llm-providers")
    def list_llm_providers() -> dict[str, Any]:
        store = app.llm_providers
        items = [p.to_public_dict() for p in store.list_providers()] if store is not None else []
        return {"providers": items, "active_model": app.model_name}

    @router.post("/api/llm-providers")
    def create_llm_provider(payload: LlmProviderIn) -> dict[str, Any]:
        try:
            entry = app.llm_providers.upsert(payload.model_dump())
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        if entry.is_default:
            app.apply_default_llm()
        return dict(entry.to_public_dict())

    @router.put("/api/llm-providers/{provider_id}")
    def update_llm_provider(provider_id: str, payload: LlmProviderIn) -> dict[str, Any]:
        try:
            entry = app.llm_providers.upsert({**payload.model_dump(), "id": provider_id})
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        if entry.is_default:
            app.apply_default_llm()
        return dict(entry.to_public_dict())


def _register_llm_action_routes(router: APIRouter, app: Any) -> None:
    @router.post("/api/llm-providers/{provider_id}/default")
    def set_default_llm_provider(provider_id: str) -> dict[str, Any]:
        try:
            entry = app.llm_providers.set_default(provider_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail="provider not found") from exc
        app.apply_default_llm()
        return dict(entry.to_public_dict())

    @router.post("/api/llm-providers/{provider_id}/test")
    def test_llm_provider(provider_id: str) -> dict[str, Any]:
        try:
            return dict(app.llm_providers.test_provider(provider_id))
        except KeyError as exc:
            raise HTTPException(status_code=404, detail="provider not found") from exc

    @router.delete("/api/llm-providers/{provider_id}")
    def delete_llm_provider(provider_id: str) -> dict[str, Any]:
        if not app.llm_providers.delete(provider_id):
            raise HTTPException(status_code=404, detail="provider not found")
        app.apply_default_llm()
        return {"ok": True}


def _register_studio_project_routes(router: APIRouter, projects: ApiProjectStore) -> None:
    @router.get("/api/studio/projects")
    def list_projects() -> dict[str, Any]:
        return {"projects": projects.list_projects()}

    @router.post("/api/studio/projects")
    def create_project(payload: StudioProjectIn) -> dict[str, Any]:
        try:
            return projects.create_project(
                name=payload.name,
                base_url=payload.base_url,
                credential_id=payload.credential_id,
                service_id=payload.service_id,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.get("/api/studio/projects/{project_id}")
    def get_project(project_id: str) -> dict[str, Any]:
        return _require_project(projects, project_id)

    @router.delete("/api/studio/projects/{project_id}")
    def delete_project(project_id: str) -> dict[str, Any]:
        if not projects.delete_project(project_id):
            raise HTTPException(status_code=404, detail="project not found")
        return {"ok": True}


def _register_studio_spec_and_case_routes(router: APIRouter, app: Any, projects: ApiProjectStore) -> None:
    @router.post("/api/studio/projects/{project_id}/import-spec")
    def import_spec(project_id: str, payload: ImportSpecIn) -> dict[str, Any]:
        proj = _require_project(projects, project_id)
        try:
            parsed = parse_openapi_spec(_load_spec_text(payload))
        except (ValueError, OSError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        patch: dict[str, Any] = {**parsed}
        if not proj.get("base_url") and parsed.get("servers"):
            patch["base_url"] = str(parsed["servers"][0]).rstrip("/")
        return projects.update_project(project_id, patch)

    @router.post("/api/studio/projects/{project_id}/compliance")
    def compliance_audit(project_id: str) -> dict[str, Any]:
        proj = _require_project(projects, project_id)
        report = run_compliance_audit(proj, model=app.model, assembler=getattr(app, "context_assembler", None))
        projects.update_project(project_id, {"compliance": report})
        return report

    @router.get("/api/studio/projects/{project_id}/cases")
    def get_cases(project_id: str) -> dict[str, Any]:
        _require_project(projects, project_id)
        return {"cases": projects.get_cases(project_id)}

    @router.put("/api/studio/projects/{project_id}/cases")
    def save_cases(project_id: str, payload: SaveCasesIn) -> dict[str, Any]:
        _require_project(projects, project_id)
        return {"cases": projects.save_cases(project_id, payload.cases)}

    @router.post("/api/studio/projects/{project_id}/generate-cases")
    def gen_cases(project_id: str, payload: GenerateCasesIn) -> dict[str, Any]:
        proj = _require_project(projects, project_id)
        generated = generate_test_cases(
            proj,
            operation_ids=payload.operation_ids,
            categories=payload.categories,
            custom_instructions=payload.custom_instructions,
            model=app.model,
            assembler=getattr(app, "context_assembler", None),
        )
        return {"cases": generated}

    @router.post("/api/studio/projects/{project_id}/generate-flow")
    def gen_flow(project_id: str, payload: GenerateFlowIn) -> dict[str, Any]:
        proj = _require_project(projects, project_id)
        return {
            "cases": generate_flow_cases(
                proj,
                goal=payload.goal,
                model=app.model,
                assembler=getattr(app, "context_assembler", None),
            )
        }


def _register_studio_plan_and_start_routes(
    router: APIRouter,
    projects: ApiProjectStore,
    runner: ApiStudioRunner,
) -> None:
    @router.post("/api/studio/projects/{project_id}/plan-run")
    def preview_plan(project_id: str, payload: PlanOrRunIn) -> dict[str, Any]:
        proj = _require_project(projects, project_id)
        cases = payload.cases if payload.cases is not None else projects.get_cases(project_id)
        steps = build_execution_plan(
            cases,
            base_url=payload.base_url.strip() or str(proj.get("base_url") or ""),
            credential_id=payload.credential_id or str(proj.get("credential_id") or ""),
            require_write_approval=payload.require_write_approval,
        )
        return {"steps": steps}

    @router.get("/api/studio/projects/{project_id}/runs")
    def list_runs(project_id: str) -> dict[str, Any]:
        _require_project(projects, project_id)
        return {"runs": projects.list_runs(project_id)}

    @router.post("/api/studio/projects/{project_id}/runs")
    def start_run(project_id: str, payload: PlanOrRunIn) -> dict[str, Any]:
        proj = _require_project(projects, project_id)
        cases = payload.cases if payload.cases is not None else projects.get_cases(project_id)
        try:
            return runner.start_run(
                project_id,
                base_url=payload.base_url.strip() or str(proj.get("base_url") or ""),
                cases=cases,
                credential_id=payload.credential_id.strip() or str(proj.get("credential_id") or ""),
                require_write_approval=payload.require_write_approval,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc


def _require_run(projects: ApiProjectStore, run_id: str) -> dict[str, Any]:
    doc = projects.get_run(run_id)
    if doc is None:
        raise HTTPException(status_code=404, detail="run not found")
    return doc


def _register_studio_run_control_routes(
    router: APIRouter,
    app: Any,
    projects: ApiProjectStore,
    runner: ApiStudioRunner,
) -> None:
    @router.get("/api/studio/runs/{run_id}")
    def get_run(run_id: str) -> dict[str, Any]:
        return _require_run(projects, run_id)

    @router.post("/api/studio/runs/{run_id}/decision")
    def decide_run(run_id: str, payload: RunDecisionIn) -> dict[str, Any]:
        try:
            return runner.decide_run(run_id, decision=payload.decision)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail="run not found") from exc
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    @router.post("/api/studio/runs/{run_id}/fork")
    def fork_run(run_id: str, payload: ForkRunIn) -> dict[str, Any]:
        try:
            return runner.fork_run(run_id, from_step_index=payload.from_step_index, overrides=payload.overrides)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail="run not found") from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.post("/api/studio/runs/{run_id}/diagnose")
    def diagnose(run_id: str) -> dict[str, Any]:
        doc = _require_run(projects, run_id)
        text = diagnose_run(doc, model=app.model, assembler=getattr(app, "context_assembler", None))
        updated = projects.save_run({**doc, "diagnosis": text})
        return {"run_id": run_id, "diagnosis": updated["diagnosis"]}

    @router.get("/api/studio/runs/{run_id}/report")
    def report(run_id: str) -> PlainTextResponse:
        doc = _require_run(projects, run_id)
        proj = projects.get_project(str(doc.get("project_id") or "")) or {"name": "API Studio"}
        md = render_verification_report(proj, doc)
        return PlainTextResponse(md, media_type="text/markdown; charset=utf-8")


def register_api_studio_routes(api: FastAPI, app: Any) -> None:
    """挂载 BYO-LLM 模型中心与 API Studio 路由。"""
    projects = app.api_projects
    runner = app.api_studio_runner
    router = APIRouter()
    _register_llm_routes(router, app)
    _register_llm_action_routes(router, app)
    _register_studio_project_routes(router, projects)
    _register_studio_spec_and_case_routes(router, app, projects)
    _register_studio_plan_and_start_routes(router, projects, runner)
    _register_studio_run_control_routes(router, app, projects, runner)
    api.include_router(router)
