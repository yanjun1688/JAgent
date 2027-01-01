"""PES 精简装配根 + HTTP 面（API 测试 + AIOps 运维双核平台）。"""

from __future__ import annotations

import json
import logging
import os
import re
import threading
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, Response, StreamingResponse

from .analytics import group_events_by_run
from .api_studio import ApiProjectStore
from .api_studio_runner import ApiStudioRunner
from .auth import CredentialStore
from .compat import console_view, export_view, run_view, runs_page, verify_view
from .config import Config, load_config, load_mcp_servers
from .context import (
    AgentInstructionsContributor,
    CompactionService,
    ContextAssembler,
    ContextLogStore,
    PromptRegistry,
    PromptSection,
    TimeContextContributor,
    WorkingDirectoryContributor,
)
from .copilot import CopilotEngine, build_default_registry
from .environments import EnvironmentStore
from .harness.artifacts import ArtifactIntegrityError, ArtifactStore
from .harness.store import EventStore
from .llm_providers import LlmProviderStore
from .logs import LogBuffer, install
from .model import from_env
from .ops.docker_adapter import DockerComposeAdapter
from .ops.incident import IncidentEngine
from .ops.local_adapter import LocalProcessAdapter
from .ops.monitor import ProactiveMonitor
from .ops.runbooks import RunbookEngine
from .ops.store import OpsStore
from .ops.telemetry import HttpTelemetryAdapter
from .ports import ModelPort, NoModel
from .routes_analytics import register_analytics_routes
from .routes_api_studio import register_api_studio_routes
from .routes_context import register_context_routes
from .routes_copilot import register_copilot_routes
from .routes_domain import register_domain_routes
from .routes_ops import register_ops_routes

_ARTIFACT_INLINE_MAX_BYTES = 5 * 1024 * 1024
_MIME_PATTERN = re.compile(
    r"^[A-Za-z0-9][A-Za-z0-9!#$&^_.+\-]{0,127}/[A-Za-z0-9][A-Za-z0-9!#$&^_.+\-]{0,127}"
    r"(?:\s*;\s*charset=[A-Za-z0-9._\-]{1,32})?$"
)


def load_dotenv() -> dict[str, str]:
    """读 `.env`（CWD → 仓库根）。"""
    candidates = [Path.cwd() / ".env", Path(__file__).resolve().parents[3] / ".env"]
    for path in candidates:
        if not path.is_file():
            continue
        env: dict[str, str] = {}
        try:
            for raw in path.read_text(encoding="utf-8-sig").splitlines():
                line = raw.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                key, value = line.split("=", 1)
                env[key.strip()] = value.strip()
        except OSError:
            continue
        return env
    return {}


@dataclass
class PesApp:
    """精简装配根：仅保留 API 测试、AIOps 运维、事件账本与凭据模型中心。"""

    root: Path
    config: Config
    store: EventStore
    model: ModelPort
    model_name: str = ""
    with_mcp: bool = True
    log_buffer: Any = None
    environments: EnvironmentStore | None = None
    credentials: CredentialStore | None = None
    artifacts: ArtifactStore | None = None
    llm_providers: LlmProviderStore | None = None
    api_projects: ApiProjectStore | None = None
    api_studio_runner: ApiStudioRunner | None = None
    ops_store: OpsStore | None = None
    runbook_engine: RunbookEngine | None = None
    incident_engine: IncidentEngine | None = None
    proactive_monitor: ProactiveMonitor | None = None
    context_log_store: ContextLogStore | None = None
    compaction_service: CompactionService | None = None
    context_assembler: ContextAssembler | None = None
    copilot_engine: CopilotEngine | None = None
    _lock: Any = field(default_factory=threading.Lock, repr=False)

    def apply_default_llm(self) -> str:
        """热切换默认 BYO-LLM 到 API Studio 与 Incident 引擎。"""
        if self.llm_providers is None:
            return self.model_name
        with self._lock:
            built, name = self.llm_providers.build_model()
            active: ModelPort = built if built is not None else NoModel()
            self.model = active
            self.model_name = name
            if self.incident_engine is not None:
                self.incident_engine.model = active
            if self.compaction_service is not None:
                self.compaction_service.model = active
            if self.copilot_engine is not None:
                self.copilot_engine.model = active
            return name

    def reload(self) -> None:
        """热重载：环境变更时刷新动态 MCP 工具缓存。"""
        if self.copilot_engine is not None:
            self.copilot_engine.registry.invalidate_dynamic()

    def close(self) -> None:
        self.store.close_waiters()
        self.store.close()


def build_pes(
    root: str | Path,
    *,
    config: Config | None = None,
    model: ModelPort | None = None,
    env: dict[str, str] | None = None,
    with_mcp: bool = True,
) -> PesApp:
    root = Path(root)
    root.mkdir(parents=True, exist_ok=True)
    config = config if config is not None else load_config()
    env_map = dict(env if env is not None else load_dotenv())
    env_map.update({k: v for k, v in os.environ.items() if k not in env_map})

    store = EventStore(root / "events.db")
    artifacts = ArtifactStore(root / "artifacts")
    credentials = CredentialStore(root / "credentials.json", env=env_map)
    environments = EnvironmentStore(
        root / "environments.json",
        defaults=load_mcp_servers(),
        default_key=env_map.get("JAGENT_MCP_API_KEY", ""),
        credentials=credentials,
    )
    llm_providers = LlmProviderStore(root / "llm_providers.json")
    api_projects = ApiProjectStore(root)
    ops_store = OpsStore(root / "ops")
    api_studio_runner = ApiStudioRunner(
        projects=api_projects, store=store, credentials=credentials, ops_store=ops_store
    )

    if model is None:
        llm_providers.seed_from_env(env_map)
        built, built_name = llm_providers.build_model()
        model = built or from_env(env_map) or NoModel()
        model_name = built_name or env_map.get("LLM_MODEL_NAME") or env_map.get("JAGENT_LLM_MODEL") or ""
    else:
        model_name = env_map.get("LLM_MODEL_NAME") or env_map.get("JAGENT_LLM_MODEL") or ""

    docker_adapter = DockerComposeAdapter()
    local_adapter = LocalProcessAdapter()
    telemetry_adapter = HttpTelemetryAdapter()
    runbook_engine = RunbookEngine(
        store=ops_store,
        runtime=docker_adapter,
        telemetry=telemetry_adapter,
        event_store=store,
        local_runtime=local_adapter,
    )
    proactive_monitor = ProactiveMonitor(
        store=ops_store,
        runtime=docker_adapter,
        telemetry=telemetry_adapter,
        projects=api_projects,
        local_runtime=local_adapter,
    )
    context_log_store = ContextLogStore(root / "context_logs")
    context_window_tokens = int(env_map.get("JAGENT_CONTEXT_WINDOW_TOKENS") or 128_000)
    output_reserve_tokens = int(env_map.get("JAGENT_CONTEXT_OUTPUT_RESERVE_TOKENS") or 4096)
    threshold_ratio = float(env_map.get("JAGENT_CONTEXT_THRESHOLD_RATIO") or 0.8)
    compaction_service = CompactionService(
        log_store=context_log_store,
        model=model,
        context_window_tokens=context_window_tokens,
        output_reserve_tokens=output_reserve_tokens,
        threshold_ratio=threshold_ratio,
    )
    registry = PromptRegistry(
        [
            PromptSection(
                name="system:identity",
                order=-1000,
                template="你是 JAgent 工程平台智能体，遵循确定性契约与最小化幻觉原则。",
            ),
        ]
    )
    context_assembler = ContextAssembler(
        log_store=context_log_store,
        registry=registry,
        contributors=(AgentInstructionsContributor(workspace=Path.cwd()),),
        runtime_contributors=(WorkingDirectoryContributor(Path.cwd()), TimeContextContributor()),
        compaction=compaction_service,
    )
    incident_engine = IncidentEngine(
        store=ops_store,
        runtime=docker_adapter,
        telemetry=telemetry_adapter,
        runbooks=runbook_engine,
        model=model,
        local_runtime=local_adapter,
        context_assembler=context_assembler,
    )
    app = PesApp(
        root=root,
        config=config,
        store=store,
        model=model,
        model_name=model_name,
        with_mcp=with_mcp,
        log_buffer=install(LogBuffer()),
        environments=environments,
        credentials=credentials,
        artifacts=artifacts,
        llm_providers=llm_providers,
        api_projects=api_projects,
        api_studio_runner=api_studio_runner,
        ops_store=ops_store,
        runbook_engine=runbook_engine,
        incident_engine=incident_engine,
        proactive_monitor=proactive_monitor,
        context_log_store=context_log_store,
        compaction_service=compaction_service,
        context_assembler=context_assembler,
    )
    app.copilot_engine = CopilotEngine(
        assembler=context_assembler,
        log_store=context_log_store,
        compaction=compaction_service,
        registry=build_default_registry(app),
        model=model,
        artifacts=artifacts,
    )
    return app


def _register_run_routes(api: FastAPI, app: PesApp) -> None:
    def _events_of(run_id: str) -> list[Any]:
        events = app.store.read(run_id=run_id)
        if not events:
            raise HTTPException(status_code=404, detail="unknown request")
        return events

    @api.get("/healthz")
    def healthz() -> dict[str, Any]:
        return {"ok": True, "policy": "pes-v2", "model": app.model_name or "none"}

    @api.get("/runs/{run_id}")
    def run_get(run_id: str, request: Request) -> Any:
        dist = Path(__file__).resolve().parents[3] / "ui-admin" / "dist" / "index.html"
        if "text/html" in request.headers.get("accept", "") and dist.is_file():
            return FileResponse(dist)
        return run_view(_events_of(run_id))

    @api.get("/api/runs")
    def runs(limit: int = 50) -> dict[str, Any]:
        return runs_page(group_events_by_run(app.store), limit=limit)

    @api.get("/api/runs/{run_id}/console")
    def run_console(run_id: str) -> dict[str, Any]:
        return console_view(_events_of(run_id))

    @api.get("/api/runs/{run_id}/verify")
    def run_verify(run_id: str) -> dict[str, Any]:
        return verify_view(_events_of(run_id))

    @api.get("/api/runs/{run_id}/export")
    def run_export(run_id: str) -> dict[str, Any]:
        return export_view(_events_of(run_id))


def _register_log_and_artifact_routes(api: FastAPI, app: PesApp) -> None:
    @api.get("/api/artifacts/{artifact_id}")
    def artifact(artifact_id: str) -> Response:
        if app.artifacts is None:
            raise HTTPException(status_code=404, detail="unknown artifact")
        try:
            data = app.artifacts.get_bytes(artifact_id)
        except FileNotFoundError:
            raise HTTPException(status_code=404, detail="unknown artifact") from None
        except ArtifactIntegrityError:
            raise HTTPException(status_code=409, detail="artifact integrity check failed") from None
        if len(data) > _ARTIFACT_INLINE_MAX_BYTES:
            raise HTTPException(status_code=413, detail="artifact too large")
        return Response(content=data, media_type="application/octet-stream")

    @api.get("/api/logs")
    def logs(after: int = -1) -> dict[str, Any]:
        items, nxt = app.log_buffer.since(after)
        return {"logs": items, "next": nxt}

    @api.get("/api/logs/stream")
    def log_stream(after: int = -1) -> StreamingResponse:
        def gen() -> Iterator[str]:
            cursor = after
            while True:
                items = app.log_buffer.wait(cursor)
                if not items:
                    yield ": keep-alive\n\n"
                    continue
                for item in items:
                    cursor = item["id"]
                    yield f"data: {json.dumps(item, ensure_ascii=False)}\n\n"

        return StreamingResponse(gen(), media_type="text/event-stream")


def create_app(app: PesApp) -> FastAPI:
    api = FastAPI(title="JAgent API & AIOps", docs_url=None, openapi_url=None)

    @api.exception_handler(Exception)
    async def _unhandled_exception_handler(_request: Request, exc: Exception) -> JSONResponse:
        logging.getLogger(__name__).exception("Unhandled error in PES API: %s", exc)
        return JSONResponse(
            status_code=500, content={"detail": "服务内部异常，请稍后重试", "error_code": "internal_error"}
        )

    _register_run_routes(api, app)
    _register_log_and_artifact_routes(api, app)
    register_analytics_routes(api, app)
    register_domain_routes(api, app)
    register_api_studio_routes(api, app)
    register_ops_routes(api, app)
    register_context_routes(api, app)
    register_copilot_routes(api, app)

    dist = Path(__file__).resolve().parents[3] / "ui-admin" / "dist"
    if (dist / "index.html").is_file():
        reserved = ("api/", "requests/", "jobs/", "capabilities", "healthz", "sessions/")
        dist_root = dist.resolve()

        @api.get("/{full_path:path}")
        def spa(full_path: str) -> Any:
            if full_path.startswith(reserved):
                raise HTTPException(status_code=404, detail="unknown endpoint")
            candidate = (dist / full_path).resolve()
            if full_path and candidate.is_file() and candidate.is_relative_to(dist_root):
                return FileResponse(candidate)
            return FileResponse(dist / "index.html")

    return api
