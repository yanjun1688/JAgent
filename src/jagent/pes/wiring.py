"""PES 装配根 + HTTP 面。

* **每请求一个隔离上下文**（I4：请求间零共享可变状态）；
* 编排走 `PesPipeline`。
"""

from __future__ import annotations

import json
import logging
import os
import re
import threading
import time
import uuid
from collections.abc import Iterator
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse, Response, StreamingResponse
from pydantic import BaseModel

from .adapters.apifox_tools import build_apifox_export_bundle
from .adapters.http_probe import build_http_probe_bundle
from .adapters.mcp import MCPClient, discover_mcp_tools
from .adapters.pytest_tool import build_pytest_runner_bundle
from .analytics import query_activity, query_evals
from .auth import CredentialStore
from .capability import CapabilityCatalog
from .chat_stream import iter_chat_sse, job_chat_reply
from .compat import (
    chat_reply,
    console_view,
    export_view,
    messages_page,
    run_view,
    runs_page,
    sessions_page,
    verify_view,
)
from .config import Config, load_config, load_mcp_servers
from .contracts import EventType
from .environments import EnvironmentStore
from .eval_service import EvalAlreadyRunningError, EvalRunManager, diff_eval_runs, promote_to_eval_case
from .harness.artifacts import ArtifactIntegrityError, ArtifactStore
from .harness.cache import ReadOnlyToolCache
from .harness.observed_schemas import ObservedSchemaStore
from .harness.registry import build_tool_registry
from .harness.store import EventStore
from .job_executor import JobExecutor, JobQueueFullError
from .job_runner import JobRunner, JobSpec
from .job_stream import iter_job_sse
from .knowledge import chapter_markdown, index_markdown
from .knowledge import chapters as catalog_chapters
from .knowledge import coverage as catalog_coverage
from .logs import LogBuffer, install
from .model import from_env
from .pipeline import PesOutcome, PesPipeline, PipelineDeps, RequestSpec
from .ports import ModelPort, NoModel
from .projection import project
from .providers import (
    BoundedCapabilityProvider,
    DirectoryProvider,
    LocalToolProvider,
    McpToolProvider,
    SubAgentProvider,
)
from .skills import SkillStore
from .state import PesState
from .subagents.bounded import build_explore_bundle, explore_capability_entry
from .subagents.coderunner import build_coderunner_bundle, coderunner_capability_entry
from .types import CommitmentPolicy
from .user_memory import UserMemoryStore

#: 产物正文内联查看的上限；超过拒绝内联（413），避免一次 GET 把内存/浏览器拖死。
_ARTIFACT_INLINE_MAX_BYTES = 5 * 1024 * 1024

#: 响应 mime 的白名单形状（防事件被污染时注入响应头）；不合法回退 octet-stream。
_MIME_PATTERN = re.compile(
    r"^[A-Za-z0-9][A-Za-z0-9!#$&^_.+\-]{0,127}/[A-Za-z0-9][A-Za-z0-9!#$&^_.+\-]{0,127}"
    r"(?:\s*;\s*charset=[A-Za-z0-9._\-]{1,32})?$"
)


def load_dotenv() -> dict[str, str]:
    """读 `.env`（CWD → 仓库根）。与 V8 的 api 启动器同语义，独立实现以免耦合。"""
    candidates = [Path.cwd() / ".env", Path(__file__).resolve().parents[2] / ".env"]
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


def _build_registry_and_catalog(
    root: Path,
    *,
    protect: Any,
    model: ModelPort,
    artifacts: ArtifactStore,
    servers: list[Any],
    use_mcp: bool,
    coderunner_budget: Any = None,
    bounded_budget: Any = None,
    environments: Any = None,
    credentials: Any = None,
) -> tuple[Any, CapabilityCatalog]:
    workspace = root / "ws"
    mcp_bundles = []
    if use_mcp:
        try:
            mcp_bundles = discover_mcp_tools(servers)
        except Exception:  # 外部工具源不可用不该阻止服务起来
            mcp_bundles = []
    registry_holder: list[Any] = []
    extra: list[Any] = [
        build_coderunner_bundle(model, artifacts, budget=coderunner_budget),
        build_explore_bundle(model, artifacts, registry_getter=lambda: registry_holder[0], budget=bounded_budget),
    ]
    if environments is not None:
        extra.append(build_apifox_export_bundle(environments))
    if credentials is not None:
        extra.append(build_pytest_runner_bundle(credentials))
        extra.append(build_http_probe_bundle(credentials))
    registry = build_tool_registry(
        workspace,
        protect=protect,
        external_bundles=mcp_bundles,
        extra_bundles=tuple(extra),
    )
    registry_holder.append(registry)
    providers: list[Any] = [LocalToolProvider(registry)]
    for server in servers if use_mcp else ():
        provider = McpToolProvider(registry, namespace=server.name)
        if provider._tools():  # noqa: SLF001 - 该 Provider 自检有无该命名空间的工具
            providers.append(provider)
    providers.append(DirectoryProvider(root / "providers"))
    providers.append(SubAgentProvider(entries=(coderunner_capability_entry(),)))
    max_iters = bounded_budget.max_iterations if bounded_budget is not None else 8
    providers.append(BoundedCapabilityProvider(entries=(explore_capability_entry(max_iterations=max_iters),)))
    return registry, CapabilityCatalog.from_providers(providers)


@dataclass
class PesApp:
    root: Path
    config: Config
    store: EventStore
    state: PesState
    registry: Any
    catalog: CapabilityCatalog
    model: ModelPort
    pipeline: PesPipeline
    model_name: str = ""
    #: 装配时是否启用 MCP。hermetic 实例（测试/回放）必须为 False：
    #: `reload()` 也不该去 discover 真实服务，否则一次环境改动就会打网络。
    with_mcp: bool = True
    log_buffer: Any = None
    environments: Any = None
    credentials: Any = None
    artifacts: Any = None
    observed_schemas: Any = None
    user_memory: UserMemoryStore | None = None
    skills: SkillStore | None = None
    jobs: JobRunner | None = None
    job_executor: JobExecutor | None = None
    _lock: Any = field(default_factory=threading.Lock, repr=False)

    def close(self) -> None:
        self.store.close_waiters()
        if self.job_executor is not None:
            self.job_executor.shutdown(cancel_active=True, timeout=5.0)
        self.store.close()
        self.state.close()

    def reload(self) -> CapabilityCatalog:
        """按当前环境清单重建注册表与能力矩阵（改完 MCP 配置立即生效，不用重启）。

        `with_mcp=False` 的 hermetic 实例永远不 discover：测试/回放不该因为一次
        环境 CRUD 就访问真实 MCP 服务。
        """
        with self._lock:
            use_mcp = self.with_mcp and self.environments is not None
            servers = self.environments.servers() if use_mcp else []
            registry, catalog = _build_registry_and_catalog(
                self.root,
                protect=self.config.protect,
                model=self.model,
                artifacts=self.artifacts,
                servers=servers,
                use_mcp=use_mcp,
                coderunner_budget=self.config.coderunner_budget,
                bounded_budget=self.config.bounded_budget,
                environments=self.environments,
                credentials=self.credentials,
            )
            self.registry = registry
            self.catalog = catalog
            self.pipeline = PesPipeline(deps=replace(self.pipeline.deps, registry=registry, catalog=catalog))
            if self.jobs is not None:
                self.jobs.pipeline = self.pipeline
            return catalog


def build_pes(
    root: str | Path,
    *,
    config: Config | None = None,
    model: ModelPort | None = None,
    env: dict[str, str] | None = None,
    with_mcp: bool = True,
    policy: CommitmentPolicy | None = None,
    stage_versions: dict[str, str] | None = None,
) -> PesApp:
    root = Path(root)
    root.mkdir(parents=True, exist_ok=True)
    config = config if config is not None else load_config()
    env_map = dict(env if env is not None else load_dotenv())
    env_map.update({k: v for k, v in os.environ.items() if k not in env_map})

    store = EventStore(root / "events.db")
    state = PesState(root / "memory.db")
    artifacts = ArtifactStore(root / "artifacts")
    workspace = root / "ws"
    workspace.mkdir(parents=True, exist_ok=True)

    # 从真实调用学到的输出结构：装配期给"没声明结构"的工具补上（W1）。
    observed_schemas = ObservedSchemaStore(root / "observed_schemas.json")
    user_memory = UserMemoryStore(root / "user_memory.json")
    skills = SkillStore(root / "skills.json")

    # 环境 = MCP 服务 + 凭据：清单落 data/environments.json，首次从 config/mcp.toml 播种。
    credentials = CredentialStore(root / "credentials.json", env=env_map)
    default_key = env_map.get("JAGENT_MCP_API_KEY", "")
    environments = EnvironmentStore(
        root / "environments.json",
        defaults=load_mcp_servers(),
        default_key=default_key,
        credentials=credentials,
    )
    # 凭据回落逻辑只在 EnvironmentStore.servers() 一处实现，热重载与本处共用。
    servers = environments.servers()

    if model is None:
        model = from_env(env_map) or NoModel()
    model_name = env_map.get("LLM_MODEL_NAME") or env_map.get("JAGENT_LLM_MODEL") or ""

    registry, catalog = _build_registry_and_catalog(
        root,
        protect=config.protect,
        model=model,
        artifacts=artifacts,
        servers=servers,
        use_mcp=with_mcp,
        coderunner_budget=config.coderunner_budget,
        bounded_budget=config.bounded_budget,
        environments=environments,
        credentials=credentials,
    )

    deps = PipelineDeps(
        config=config,
        store=store,
        state=state,
        registry=registry,
        catalog=catalog,
        model=model,
        artifacts=artifacts,
        root=root,
        policy=policy or CommitmentPolicy(),
        stage_versions=stage_versions or {"planning": "llm", "summarizing": "llm"},
        rules=tuple(getattr(config, "pes_rules", ()) or ()),
        observed_schemas=observed_schemas,
        model_name=model_name,
        tool_cache=ReadOnlyToolCache.from_env(),
        user_memory=user_memory,
        skills=skills,
    )
    pipeline = PesPipeline(deps=deps)
    jobs = JobRunner(pipeline=pipeline, store=store, model=model, root=root, config=config)
    job_executor = JobExecutor(jobs)
    return PesApp(
        root=root,
        config=config,
        store=store,
        state=state,
        registry=registry,
        catalog=catalog,
        model=model,
        pipeline=pipeline,
        model_name=model_name,
        with_mcp=with_mcp,
        log_buffer=install(LogBuffer()),
        environments=environments,
        credentials=credentials,
        artifacts=artifacts,
        observed_schemas=observed_schemas,
        user_memory=user_memory,
        skills=skills,
        jobs=jobs,
        job_executor=job_executor,
    )


# --------------------------------------------------------------------------- #
# HTTP
# --------------------------------------------------------------------------- #
class RequestIn(BaseModel):
    text: str
    session_id: str = "s_main"
    pipeline: str = "system"
    tenant_id: str = "default"


class DecisionIn(BaseModel):
    """前端只传 `{decision, comment}`；`approval_id` 缺省时取该 run 未决的审批。"""

    decision: str
    approval_id: str = ""
    delta: str = ""
    comment: str = ""
    background: bool = False


class AnswerIn(BaseModel):
    text: str
    background: bool = False


class ChatIn(BaseModel):
    """前端 `/chat` 的请求体：`answers` 是澄清回答（key → value）。"""

    text: str = ""
    answers: dict[str, str] | None = None
    session_id: str = "s_main"
    mode: str = "auto"
    max_epochs: int | None = None


class CancelIn(BaseModel):
    reason: str = "user cancelled"


class JobIn(BaseModel):
    goal: str
    max_epochs: int | None = None
    background: bool = False


class EnvironmentIn(BaseModel):
    """前端 `EnvironmentUpsert`：`base_url` 是 MCP 端点，`auth.value` 是凭据。

    只收 PES 真正会用的字段。旧前端发来的 `headers` / `tls_allow_self_signed`
    会被 Pydantic 静默忽略（不是报错），避免升级瞬间 422。
    """

    env_id: str = ""
    name: str = ""
    base_url: str = ""
    auth: dict[str, str] = {}
    headers: dict[str, str] | None = None
    credential_id: str | None = None
    note: str = ""


class CredentialIn(BaseModel):
    cred_id: str = ""
    name: str = ""
    scheme: str = "bearer"
    secret: str | None = None
    env_ref: str | None = None
    header_name: str | None = None
    param_name: str | None = None
    username: str | None = None
    note: str | None = None


def create_app(app: PesApp) -> FastAPI:  # noqa: C901 - 10 个端点集中注册，拆文件反而增加跳转
    api = FastAPI(title="JAgent PES", docs_url=None, openapi_url=None)
    jobs = app.jobs
    if jobs is None:
        raise RuntimeError("JobRunner is not configured for this app")
    app.pipeline.expire_all_stale_approvals()

    @api.exception_handler(Exception)
    async def _unhandled_exception_handler(_request: Request, exc: Exception) -> JSONResponse:
        logging.getLogger(__name__).exception("Unhandled error in PES API: %s", exc)
        return JSONResponse(
            status_code=500,
            content={"detail": "服务内部异常，请稍后重试", "error_code": "internal_error"},
        )

    @api.get("/healthz")
    def healthz() -> dict[str, Any]:
        return {
            "ok": True,
            "policy": "pes-v2",
            "capabilities": len(app.catalog),
            "model": app.model_name or "none",
            "stages": {"planning": "llm", "executing": "topological", "summarizing": "llm"},
        }

    @api.post("/requests")
    def create_request(payload: RequestIn) -> dict[str, Any]:
        outcome = app.pipeline.handle(
            RequestSpec(
                text=payload.text,
                session_id=payload.session_id,
                pipeline=payload.pipeline,
                tenant_id=payload.tenant_id,
            )
        )
        return _outcome_payload(outcome)

    @api.get("/requests/{request_id}")
    def get_request(request_id: str) -> dict[str, Any]:
        view = project(app.store.read(run_id=request_id))
        if view.events == 0:
            raise HTTPException(status_code=404, detail="unknown request")
        return _view_payload(view)

    @api.get("/requests/{request_id}/trace")
    def get_trace(request_id: str) -> dict[str, Any]:
        events = app.store.read(run_id=request_id)
        if not events:
            raise HTTPException(status_code=404, detail="unknown request")
        view = project(events)
        return {
            "request_id": request_id,
            "stages": view.stages,
            "steps": {k: {"tool": v.tool, "status": v.status, "decision": v.decision} for k, v in view.steps.items()},
            "models_by_stage": view.models_by_stage(),
            "decisions": view.decisions,
            "revisions": view.revised,
        }

    @api.get("/requests/{request_id}/events")
    def get_events(request_id: str) -> dict[str, Any]:
        """原始事件流：append-only 的唯一真相，原样给前端（不折叠、不改写）。"""
        events = app.store.read(run_id=request_id)
        if not events:
            raise HTTPException(status_code=404, detail="unknown request")
        return {
            "request_id": request_id,
            "events": [
                {
                    "seq": e.seq,
                    "type": e.type.value,
                    "stage": e.payload.get("stage", ""),
                    # 时间与步骤归属：没有它们，事件查看器只能看 seq，看不出卡在哪一步。
                    "at": e.at,
                    "step_id": e.step_id,
                    "payload": e.payload,
                }
                for e in events
            ],
        }

    @api.post("/requests/{request_id}/answer")
    def answer(request_id: str, payload: AnswerIn) -> dict[str, Any]:
        try:
            outcome = app.pipeline.answer(request_id, text=payload.text)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        _resume_parent_job(app, outcome.request_id)
        return _outcome_payload(outcome)

    @api.post("/requests/{request_id}/decision")
    def decide(request_id: str, payload: DecisionIn) -> dict[str, Any]:
        try:
            outcome = app.pipeline.decide(
                request_id,
                approval_id=payload.approval_id,
                decision=payload.decision,
                delta=payload.delta,
            )
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        _resume_parent_job(app, outcome.request_id)
        return _outcome_payload(outcome)

    @api.post("/requests/{request_id}/cancel")
    def cancel(request_id: str, payload: CancelIn | None = None) -> dict[str, Any]:
        app.pipeline.cancel(request_id, (payload.reason if payload else "user cancelled"))
        _resume_parent_job(app, request_id)
        view = project(app.store.read(run_id=request_id))
        return _view_payload(view)

    # ---------------------------------------------------------------- E5 Job --
    @api.get("/jobs")
    def list_jobs(limit: int = 50) -> dict[str, Any]:
        return {"jobs": [v.to_dict() for v in jobs.list_jobs(limit=limit)]}

    @api.post("/jobs", response_model=None)
    def create_job(payload: JobIn) -> dict[str, Any] | JSONResponse:
        spec = JobSpec(goal=payload.goal, max_epochs=payload.max_epochs)
        if payload.background and app.job_executor is not None:
            try:
                view = app.job_executor.submit_async(spec)
            except JobQueueFullError as exc:
                raise HTTPException(status_code=429, detail=str(exc)) from exc
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
            return JSONResponse(status_code=202, content=view.to_dict())
        try:
            view = jobs.submit(spec)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return view.to_dict()

    @api.get("/jobs/{job_id}")
    def get_job(job_id: str) -> dict[str, Any]:
        try:
            return jobs.view(job_id).to_dict()
        except KeyError as exc:
            raise HTTPException(status_code=404, detail="unknown job") from exc

    @api.get("/jobs/{job_id}/stream")
    async def stream_job(
        job_id: str,
        request: Request,
        after_seq: int = 0,
        include_runs: bool = True,
        follow: bool = True,
    ) -> StreamingResponse:
        try:
            jobs.view(job_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail="unknown job") from exc
        cursor = after_seq
        if cursor == 0:
            raw_last = request.headers.get("last-event-id", "").strip()
            if raw_last.isdigit():
                cursor = int(raw_last)
        stream = iter_job_sse(
            app.store,
            job_id,
            is_disconnected=request.is_disconnected,
            after_seq=cursor,
            include_runs=include_runs,
            follow=follow,
        )
        return StreamingResponse(stream, media_type="text/event-stream")

    @api.post("/jobs/{job_id}/decision", response_model=None)
    def decide_job(job_id: str, payload: DecisionIn) -> dict[str, Any] | JSONResponse:
        if payload.background and app.job_executor is not None:
            try:
                view = app.job_executor.decide_async(
                    job_id, decision=payload.decision, approval_id=payload.approval_id, delta=payload.delta
                )
            except KeyError as exc:
                raise HTTPException(status_code=404, detail=str(exc)) from exc
            except JobQueueFullError as exc:
                raise HTTPException(status_code=429, detail=str(exc)) from exc
            except ValueError as exc:
                raise HTTPException(status_code=409, detail=str(exc)) from exc
            return JSONResponse(status_code=202, content=view.to_dict())
        try:
            view = jobs.decide(job_id, decision=payload.decision, approval_id=payload.approval_id, delta=payload.delta)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        return view.to_dict()

    @api.post("/jobs/{job_id}/answer", response_model=None)
    def answer_job(job_id: str, payload: AnswerIn) -> dict[str, Any] | JSONResponse:
        if payload.background and app.job_executor is not None:
            try:
                view = app.job_executor.answer_async(job_id, text=payload.text)
            except KeyError as exc:
                raise HTTPException(status_code=404, detail=str(exc)) from exc
            except JobQueueFullError as exc:
                raise HTTPException(status_code=429, detail=str(exc)) from exc
            except ValueError as exc:
                raise HTTPException(status_code=409, detail=str(exc)) from exc
            return JSONResponse(status_code=202, content=view.to_dict())
        try:
            view = jobs.answer(job_id, text=payload.text)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        return view.to_dict()

    @api.post("/jobs/{job_id}/cancel")
    def cancel_job(job_id: str, payload: CancelIn | None = None) -> dict[str, Any]:
        try:
            view = jobs.cancel(job_id, payload.reason if payload else "user cancelled")
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        return view.to_dict()

    @api.get("/capabilities")
    def capabilities(view: str = "planner") -> dict[str, Any]:
        if view == "planner":
            return {"count": len(app.catalog), "capabilities": app.catalog.expose()}
        return {"count": len(app.catalog), "capabilities": [c.to_dict() for c in app.catalog.all()]}

    @api.get("/sessions/{session_id}/memory")
    def memory(session_id: str) -> dict[str, Any]:
        return {"session_id": session_id, "memory": app.state.session_get(session_id)}

    @api.get("/requests/{request_id}/writeback", response_class=PlainTextResponse)
    def writeback(request_id: str) -> str:
        """写回正文：`target → 落账 JSON 字符串`。未知请求 404，与事件端点一致。"""
        if not app.store.read(run_id=request_id):
            raise HTTPException(status_code=404, detail="unknown request")
        return json.dumps(app.state.read_back(request_id), ensure_ascii=False, indent=2)

    # ====================================================================== #
    # 兼容层：前端 `ui-admin/` 已依赖的字段形状（见 compat.py 顶部说明）
    # ====================================================================== #
    def _grouped() -> dict[str, list[Any]]:
        grouped: dict[str, list[Any]] = {}
        for event in app.store.read():
            request_id = event.payload.get("run_id")
            if isinstance(request_id, str) and request_id:
                grouped.setdefault(request_id, []).append(event)
        return grouped

    def _events_of(request_id: str) -> list[Any]:
        events = app.store.read(run_id=request_id)
        if not events:
            raise HTTPException(status_code=404, detail="unknown run")
        return events

    def _pending_request_of_session(session_id: str) -> str:
        """该会话最近一次请求若仍在等澄清，返回它的 request_id。"""
        latest: tuple[int, str] | None = None
        for request_id, events in _grouped().items():
            if not events or events[0].session_id != session_id:
                continue
            if latest is None or events[0].seq > latest[0]:
                latest = (events[0].seq, request_id)
        if latest is None:
            return ""
        view = project(app.store.read(run_id=latest[1]))
        return latest[1] if view.status == "needs_input" else ""

    _safe_ws_id = re.compile(r"^[A-Za-z0-9_-]{1,64}$")

    def _chat_workspace_rel(session_id: str) -> str:
        """为 /chat 会话分配稳定工作区：job:<id> 复用 jobs/<id>/ws，普通会话复用 ws/sessions/<id>。"""
        if session_id.startswith("job:"):
            job_id = session_id.removeprefix("job:")
            if _safe_ws_id.fullmatch(job_id):
                return f"jobs/{job_id}/ws"
        if _safe_ws_id.fullmatch(session_id):
            return f"ws/sessions/{session_id}"
        return ""

    @api.post("/chat")
    def chat(payload: ChatIn) -> dict[str, Any]:
        """一句话入口：新请求，或对上一次澄清作答。"""
        text = payload.text or ""
        if payload.answers:
            text = (text + " " + "；".join(f"{k}: {v}" for k, v in payload.answers.items())).strip()
        if not text:
            raise HTTPException(status_code=400, detail="text is required")

        pending = _pending_request_of_session(payload.session_id)
        if pending:
            outcome = app.pipeline.answer(pending, text=text)
            reply = chat_reply(app.store.read(run_id=outcome.request_id), session_id=payload.session_id)
            reply["mode"] = "single"
            return reply
        norm_mode = (payload.mode or "auto").strip().lower()
        ws_rel = _chat_workspace_rel(payload.session_id)
        if norm_mode == "multi":
            view = jobs.submit(
                JobSpec(
                    goal=text,
                    max_epochs=payload.max_epochs,
                    session_id=payload.session_id,
                    workspace_rel=ws_rel,
                )
            )
            return job_chat_reply(app, view, session_id=payload.session_id)
        outcome = app.pipeline.handle(RequestSpec(text=text, session_id=payload.session_id, workspace_rel=ws_rel))
        if norm_mode == "auto" and outcome.status == "completed" and outcome.needs_more_epochs:
            adopted = jobs.adopt_first_epoch(
                goal=text,
                first_run_id=outcome.request_id,
                session_id=payload.session_id,
                workspace_rel=ws_rel,
                max_epochs=payload.max_epochs,
            )
            final_view = jobs.run(adopted.job_id)
            return job_chat_reply(app, final_view, session_id=payload.session_id)
        reply = chat_reply(app.store.read(run_id=outcome.request_id), session_id=payload.session_id)
        reply["mode"] = "single"
        return reply

    @api.post("/chat/stream")
    async def chat_stream(payload: ChatIn, request: Request) -> StreamingResponse:
        """工作台单轮对话实时 SSE 流式入口。"""
        text = (payload.text or "").strip()
        if payload.answers:
            text = (text + " " + "；".join(f"{k}: {v}" for k, v in payload.answers.items())).strip()
        if not text:
            raise HTTPException(status_code=400, detail="text is required")

        pending = _pending_request_of_session(payload.session_id)
        stream = iter_chat_sse(
            app,
            text=text,
            session_id=payload.session_id,
            workspace_rel=_chat_workspace_rel(payload.session_id),
            pending_request_id=pending,
            is_disconnected=request.is_disconnected,
            mode=payload.mode,
            max_epochs=payload.max_epochs,
        )
        return StreamingResponse(stream, media_type="text/event-stream")

    @api.post("/runs/{run_id}/decision")
    def run_decision(run_id: str, payload: DecisionIn) -> dict[str, Any]:
        approval_id = payload.approval_id or _open_approval(app.store.read(run_id=run_id))
        if not approval_id:
            raise HTTPException(status_code=409, detail="no pending approval")
        try:
            outcome = app.pipeline.decide(
                run_id,
                approval_id=approval_id,
                decision=payload.decision,
                delta=payload.delta,
            )
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        _resume_parent_job(app, outcome.request_id)
        events = app.store.read(run_id=outcome.request_id)
        return chat_reply(events, session_id=_session_of(events))

    @api.post("/runs/{run_id}/cancel")
    def run_cancel(run_id: str, payload: CancelIn | None = None) -> dict[str, Any]:
        app.pipeline.cancel(run_id, (payload.reason if payload else "user cancelled"))
        _resume_parent_job(app, run_id)
        events = app.store.read(run_id=run_id)
        return chat_reply(events, session_id=_session_of(events))

    @api.get("/runs/{run_id}")
    def run_get(run_id: str, request: Request) -> Any:
        # 浏览器直接打开 /runs/<id>（刷新深链）时要给 SPA，而不是 JSON。
        if "text/html" in request.headers.get("accept", ""):
            index = _spa_index()
            if index is not None:
                return FileResponse(index)
        app.pipeline.expire_stale_approval(run_id)
        return run_view(_events_of(run_id))

    @api.get("/api/runs")
    def runs(limit: int = 50) -> dict[str, Any]:
        return runs_page(_grouped(), limit=limit)

    repo_root = Path(__file__).resolve().parents[3]

    @api.get("/api/analytics/activity")
    def analytics_activity(
        q: str = "",
        kind: str = "all",
        status: str = "",
        page: int = 1,
        page_size: int = 20,
    ) -> dict[str, Any]:
        return query_activity(app.store, jobs, q=q, kind=kind, status=status, page=page, page_size=page_size)

    repo_root = Path(__file__).resolve().parents[3]
    eval_manager = EvalRunManager(
        root=app.root,
        cases_dir=repo_root / "evals" / "cases",
        baseline_path=repo_root / "data" / "eval_baseline.json",
    )

    @api.get("/api/analytics/evals")
    def analytics_evals(
        q: str = "",
        category: str = "",
        mode: str = "all",
        status: str = "all",
        run_id: str = "",
        page: int = 1,
        page_size: int = 20,
    ) -> dict[str, Any]:
        try:
            return query_evals(
                repo_root,
                q=q,
                category=category,
                mode=mode,
                status=status,
                run_id=run_id,
                page=page,
                page_size=page_size,
                eval_runs_dir=eval_manager.runs_dir,
                eval_promoted_dir=eval_manager.promoted_dir,
                active_run=eval_manager.status()["active_run"],
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @api.get("/api/analytics/evals/diff")
    def analytics_evals_diff(base: str, target: str) -> dict[str, Any]:
        try:
            result = diff_eval_runs(eval_manager.runs_dir, eval_manager.baseline_path, base, target)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        if result is None:
            raise HTTPException(status_code=404, detail="eval run not found")
        return result

    @api.post("/api/analytics/evals/promote", status_code=201)
    def promote_analytics_eval(payload: dict[str, Any]) -> dict[str, Any]:
        tools_raw = payload.get("must_use_tools") or ()
        tools = [str(t) for t in tools_raw] if isinstance(tools_raw, (list, tuple)) else []
        try:
            case = promote_to_eval_case(
                eval_manager.promoted_dir,
                source_kind=str(payload.get("source_kind") or ""),
                source_id=str(payload.get("source_id") or ""),
                prompt=str(payload.get("prompt") or ""),
                category=str(payload.get("category") or "flow"),
                expected_status=str(payload.get("expected_status") or "completed"),
                must_use_tools=tools,
            )
            return case.to_dict()
        except FileExistsError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @api.post("/api/analytics/evals/run", status_code=202)
    def run_analytics_eval(payload: dict[str, Any] | None = None) -> dict[str, Any]:
        body = payload or {}
        mode = str(body.get("mode") or "offline")
        update_baseline = bool(body.get("update_baseline", mode == "online"))
        try:
            return eval_manager.start(mode, update_baseline=update_baseline)
        except EvalAlreadyRunningError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @api.get("/api/memory")
    def list_user_memory(user_id: str = "default", status: str = "all") -> dict[str, Any]:
        store_um = app.user_memory
        if store_um is None:
            return {"items": [], "pending_count": 0, "settings": {"auto_extract": True, "auto_approve": False}}
        items = store_um.list_items(user_id=user_id, status=status)
        pending_count = len(store_um.list_items(user_id=user_id, status="pending"))
        return {
            "items": [item.to_dict() for item in items],
            "pending_count": pending_count,
            "settings": store_um.get_settings(user_id).to_dict(),
        }

    @api.post("/api/memory", status_code=201)
    def create_user_memory(payload: dict[str, Any]) -> dict[str, Any]:
        store_um = app.user_memory
        if store_um is None:
            raise HTTPException(status_code=503, detail="user memory not initialized")
        raw_tags = payload.get("tags") or ()
        tags = [str(t) for t in raw_tags] if isinstance(raw_tags, (list, tuple)) else []
        try:
            item = store_um.add(
                str(payload.get("content") or ""),
                user_id=str(payload.get("user_id") or "default"),
                kind=str(payload.get("kind") or "semantic"),
                tags=tags,
                source="manual",
                status=str(payload.get("status") or "active"),
            )
            return item.to_dict()
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @api.put("/api/memory/settings")
    def update_user_memory_settings(payload: dict[str, Any]) -> dict[str, Any]:
        store_um = app.user_memory
        if store_um is None:
            raise HTTPException(status_code=503, detail="user memory not initialized")
        uid = str(payload.get("user_id") or "default")
        auto_extract = payload.get("auto_extract")
        auto_approve = payload.get("auto_approve")
        nxt = store_um.update_settings(
            uid,
            auto_extract=bool(auto_extract) if auto_extract is not None else None,
            auto_approve=bool(auto_approve) if auto_approve is not None else None,
        )
        return nxt.to_dict()

    @api.put("/api/memory/{mem_id}")
    def update_user_memory(mem_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        store_um = app.user_memory
        if store_um is None:
            raise HTTPException(status_code=503, detail="user memory not initialized")
        raw_tags = payload.get("tags")
        tags = [str(t) for t in raw_tags] if isinstance(raw_tags, (list, tuple)) else None
        try:
            item = store_um.update(
                mem_id,
                content=str(payload["content"]) if "content" in payload and payload["content"] is not None else None,
                kind=str(payload["kind"]) if "kind" in payload and payload["kind"] is not None else None,
                tags=tags,
                status=str(payload["status"]) if "status" in payload and payload["status"] is not None else None,
            )
            return item.to_dict()
        except KeyError as exc:
            raise HTTPException(status_code=404, detail="memory not found") from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @api.post("/api/memory/{mem_id}/approve")
    def approve_user_memory(mem_id: str) -> dict[str, Any]:
        if app.user_memory is None:
            raise HTTPException(status_code=503, detail="user memory not initialized")
        try:
            return app.user_memory.approve(mem_id).to_dict()
        except KeyError as exc:
            raise HTTPException(status_code=404, detail="memory not found") from exc

    @api.post("/api/memory/{mem_id}/dismiss")
    def dismiss_user_memory(mem_id: str) -> dict[str, Any]:
        if app.user_memory is None:
            raise HTTPException(status_code=503, detail="user memory not initialized")
        try:
            return app.user_memory.dismiss(mem_id).to_dict()
        except KeyError as exc:
            raise HTTPException(status_code=404, detail="memory not found") from exc

    @api.delete("/api/memory/{mem_id}")
    def delete_user_memory(mem_id: str) -> dict[str, Any]:
        if app.user_memory is None:
            raise HTTPException(status_code=503, detail="user memory not initialized")
        if not app.user_memory.delete(mem_id):
            raise HTTPException(status_code=404, detail="memory not found")
        return {"deleted": True, "id": mem_id}

    @api.get("/api/skills")
    def list_skills(user_id: str = "default") -> dict[str, Any]:
        if app.skills is None:
            return {"items": []}
        return {"items": [s.to_dict() for s in app.skills.list_skills(user_id=user_id)]}

    @api.post("/api/skills", status_code=201)
    def create_skill(payload: dict[str, Any]) -> dict[str, Any]:
        if app.skills is None:
            raise HTTPException(status_code=503, detail="skills store not initialized")
        raw_triggers = payload.get("triggers") or ()
        triggers = [str(t) for t in raw_triggers] if isinstance(raw_triggers, (list, tuple)) else []
        raw_caps = payload.get("recommended_capabilities") or ()
        caps = [str(c) for c in raw_caps] if isinstance(raw_caps, (list, tuple)) else []
        try:
            item = app.skills.create(
                name=str(payload.get("name") or ""),
                description=str(payload.get("description") or ""),
                triggers=triggers,
                instructions=str(payload.get("instructions") or ""),
                recommended_capabilities=caps,
                prompt_template=str(payload.get("prompt_template") or ""),
                user_id=str(payload.get("user_id") or "default"),
            )
            return item.to_dict()
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @api.put("/api/skills/{skill_id}")
    def update_skill(skill_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        if app.skills is None:
            raise HTTPException(status_code=503, detail="skills store not initialized")
        raw_triggers = payload.get("triggers")
        triggers = [str(t) for t in raw_triggers] if isinstance(raw_triggers, (list, tuple)) else None
        raw_caps = payload.get("recommended_capabilities")
        caps = [str(c) for c in raw_caps] if isinstance(raw_caps, (list, tuple)) else None
        try:
            item = app.skills.update(
                skill_id,
                user_id=str(payload.get("user_id") or "default"),
                enabled=bool(payload["enabled"]) if "enabled" in payload and payload["enabled"] is not None else None,
                name=str(payload["name"]) if "name" in payload and payload["name"] is not None else None,
                description=(
                    str(payload["description"])
                    if "description" in payload and payload["description"] is not None
                    else None
                ),
                triggers=triggers,
                instructions=(
                    str(payload["instructions"])
                    if "instructions" in payload and payload["instructions"] is not None
                    else None
                ),
                recommended_capabilities=caps,
                prompt_template=(
                    str(payload["prompt_template"])
                    if "prompt_template" in payload and payload["prompt_template"] is not None
                    else None
                ),
            )
            return item.to_dict()
        except KeyError as exc:
            raise HTTPException(status_code=404, detail="skill not found") from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @api.delete("/api/skills/{skill_id}")
    def delete_skill(skill_id: str, user_id: str = "default") -> dict[str, Any]:
        if app.skills is None:
            raise HTTPException(status_code=503, detail="skills store not initialized")
        try:
            if not app.skills.delete(skill_id, user_id=user_id):
                raise HTTPException(status_code=404, detail="skill not found")
            return {"deleted": True, "id": skill_id}
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @api.post("/api/skills/import")
    def import_skill(body: dict[str, Any]) -> dict[str, Any]:
        if app.skills is None:
            raise HTTPException(status_code=503, detail="skills store not initialized")
        user_id = str(body.get("user_id") or "default")
        mode = str(body.get("mode") or "paste").strip().lower()
        try:
            if mode == "paste":
                raw_scripts = body.get("scripts")
                scripts = dict(raw_scripts) if isinstance(raw_scripts, dict) else None
                item = app.skills.import_from_markdown(
                    str(body.get("content") or ""),
                    user_id=user_id,
                    scripts=scripts,
                )
            elif mode == "url":
                item = app.skills.import_from_url(str(body.get("url") or ""), user_id=user_id)
            elif mode == "local_path":
                item = app.skills.import_from_local_path(str(body.get("path") or ""), user_id=user_id)
            else:
                raise ValueError(f"不支持的导入模式: {mode!r}")
            return item.to_dict()
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except OSError as exc:
            raise HTTPException(status_code=400, detail=f"导入失败: {exc}") from exc

    @api.get("/api/skills/{skill_id}/files")
    def get_skill_files(skill_id: str, user_id: str = "default") -> dict[str, Any]:
        if app.skills is None:
            raise HTTPException(status_code=503, detail="skills store not initialized")
        try:
            return app.skills.read_files(skill_id, user_id=user_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail="skill not found") from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @api.get("/api/runs/{run_id}/console")
    def run_console(run_id: str) -> dict[str, Any]:
        return console_view(_events_of(run_id))

    @api.get("/api/runs/{run_id}/verify")
    def run_verify(run_id: str) -> dict[str, Any]:
        return verify_view(_events_of(run_id))

    @api.get("/api/runs/{run_id}/export")
    def run_export(run_id: str) -> dict[str, Any]:
        return export_view(_events_of(run_id))

    @api.get("/api/sessions")
    def sessions() -> dict[str, Any]:
        return sessions_page(_grouped())

    @api.post("/api/sessions")
    def create_session() -> dict[str, Any]:
        return {"session_id": "s_" + uuid.uuid4().hex[:12]}

    @api.get("/api/sessions/{session_id}/messages")
    def session_messages(session_id: str, limit: int = 200) -> dict[str, Any]:
        return messages_page(_grouped(), session_id, limit=limit)

    @api.get("/requests/{request_id}/artifacts/{artifact_id}")
    def artifact_content(request_id: str, artifact_id: str) -> Response:
        """产物正文（V5）：只读该请求自己落账的产物；mime 取落账值；超大拒绝内联。"""
        events = app.store.read(run_id=request_id)
        if not events:
            raise HTTPException(status_code=404, detail="unknown request")
        record = next(
            (
                event.payload
                for event in events
                if event.type is EventType.ARTIFACT_WRITTEN
                and str(event.payload.get("artifact_id") or "") == artifact_id
            ),
            None,
        )
        if record is None:
            raise HTTPException(status_code=404, detail="unknown artifact")
        try:
            size = app.artifacts.size(artifact_id)
        except (ValueError, FileNotFoundError):  # 非内容寻址 id / 文件不在
            raise HTTPException(status_code=404, detail="unknown artifact") from None
        if size > _ARTIFACT_INLINE_MAX_BYTES:
            # 先看体积再读内容：超大产物不该先被读进内存再拒绝。
            raise HTTPException(status_code=413, detail="artifact too large for inline view")
        try:
            data = app.artifacts.get_bytes(artifact_id)
        except (ValueError, FileNotFoundError):
            raise HTTPException(status_code=404, detail="unknown artifact") from None
        except ArtifactIntegrityError:
            # fail-closed：内容被替换时不把污染内容当证据。
            raise HTTPException(status_code=409, detail="artifact integrity check failed") from None
        if len(data) > _ARTIFACT_INLINE_MAX_BYTES:  # stat 与读取之间文件变大的兜底
            raise HTTPException(status_code=413, detail="artifact too large for inline view")
        mime = str(record.get("mime") or "")
        if not _MIME_PATTERN.fullmatch(mime):
            mime = "application/octet-stream"
        return Response(content=data, media_type=mime)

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

    # 领域接口：PES 没有对应概念，返回空形状让页面显示空态（README §7 写明未接入）。
    @api.get("/api/environments")
    def environments() -> dict[str, Any]:
        """环境 = MCP 服务 + 凭据（见 `pes/environments.py`）。"""
        return {"environments": app.environments.rows(), "active": app.environments.active()}

    def _upsert_environment(env_id: str, payload: EnvironmentIn) -> dict[str, Any]:
        key = (payload.env_id or env_id or payload.name).strip()
        if not key:
            raise HTTPException(status_code=400, detail="env_id 不能为空")
        url = (payload.base_url or "").strip()
        if url and not url.startswith(("http://", "https://")):
            raise HTTPException(status_code=400, detail="base_url 必须是 http(s):// 开头")
        app.environments.upsert(
            env_id=key,
            name=payload.name or key,
            url=url,
            api_key=(payload.auth or {}).get("value", ""),
            note=payload.note,
            auth_type=(payload.auth or {}).get("type"),
            headers=payload.headers,
            credential_id=payload.credential_id,
        )
        app.reload()
        return {"status": "ok"}

    @api.post("/api/environments")
    def environment_create(payload: EnvironmentIn) -> dict[str, Any]:
        return _upsert_environment("", payload)

    @api.put("/api/environments/{env_id}")
    def environment_put(env_id: str, payload: EnvironmentIn) -> dict[str, Any]:
        _upsert_environment(env_id, payload)
        key = (payload.env_id or env_id or payload.name).strip()
        return {"status": "ok", "environment": app.environments.row_of(key)}

    @api.delete("/api/environments/{env_id}")
    def environment_delete(env_id: str) -> dict[str, Any]:
        if not app.environments.delete(env_id):
            raise HTTPException(status_code=404, detail="unknown environment")
        app.reload()
        return {"status": "ok"}

    @api.post("/api/environments/{env_id}/activate")
    def environment_activate(env_id: str) -> dict[str, Any]:
        if not app.environments.set_enabled(env_id, True):
            raise HTTPException(status_code=404, detail="unknown environment")
        app.reload()
        return {"status": "ok", "env_id": env_id, "enabled": True}

    @api.post("/api/environments/{env_id}/deactivate")
    def environment_deactivate_one(env_id: str) -> dict[str, Any]:
        if not app.environments.set_enabled(env_id, False):
            raise HTTPException(status_code=404, detail="unknown environment")
        app.reload()
        return {"status": "ok", "env_id": env_id, "enabled": False}

    @api.post("/api/environments/{env_id}/ping")
    def environment_ping(env_id: str) -> dict[str, Any]:
        server = app.environments.server_of(env_id)
        if server is None:
            raise HTTPException(status_code=404, detail="unknown environment")
        if not server.url.startswith(("http://", "https://")):
            return {
                "ok": False,
                "env_id": env_id,
                "tools_count": 0,
                "latency_ms": 0,
                "error": "base_url 必须是 http(s):// 开头",
            }
        t0 = time.monotonic()
        try:
            client = MCPClient(
                server.url,
                server.api_key,
                auth_type=server.auth_type,
                headers=server.headers,
                resolved_auth=server.resolved_auth,
            )
            client.initialize(timeout=5.0)
            tools = client.list_tools(timeout=5.0)
            elapsed_ms = int((time.monotonic() - t0) * 1000)
            return {
                "ok": True,
                "env_id": env_id,
                "tools_count": len(tools),
                "latency_ms": elapsed_ms,
                "error": "",
            }
        except Exception as exc:  # noqa: BLE001
            elapsed_ms = int((time.monotonic() - t0) * 1000)
            return {
                "ok": False,
                "env_id": env_id,
                "tools_count": 0,
                "latency_ms": elapsed_ms,
                "error": str(exc) or exc.__class__.__name__,
            }

    @api.post("/api/environments/deactivate")
    def environment_deactivate() -> dict[str, Any]:
        app.environments.disable_all()
        app.reload()
        return {"status": "ok"}

    @api.get("/api/credentials")
    def credentials_list() -> dict[str, Any]:
        usage = app.environments.credential_usage()
        return {"credentials": app.credentials.rows(usage_map=usage)}

    def _upsert_credential(cred_id: str, payload: CredentialIn) -> dict[str, Any]:
        key = (payload.cred_id or cred_id or payload.name).strip()
        if not key:
            raise HTTPException(status_code=400, detail="cred_id 不能为空")
        try:
            app.credentials.upsert(
                cred_id=key,
                name=payload.name or key,
                scheme=payload.scheme,
                secret=payload.secret,
                env_ref=payload.env_ref,
                header_name=payload.header_name,
                param_name=payload.param_name,
                username=payload.username,
                note=payload.note,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        app.reload()
        usage = app.environments.credential_usage()
        return {"status": "ok", "credential": app.credentials.row_of(key, usage_map=usage)}

    @api.post("/api/credentials")
    def credential_create(payload: CredentialIn) -> dict[str, Any]:
        return _upsert_credential("", payload)

    @api.put("/api/credentials/{cred_id}")
    def credential_put(cred_id: str, payload: CredentialIn) -> dict[str, Any]:
        return _upsert_credential(cred_id, payload)

    @api.delete("/api/credentials/{cred_id}")
    def credential_delete(cred_id: str) -> dict[str, Any]:
        used_by = app.environments.credential_usage().get(cred_id, [])
        if used_by:
            raise HTTPException(
                status_code=409,
                detail=f"凭据正被 MCP 服务引用：{', '.join(used_by)}",
            )
        if not app.credentials.delete(cred_id):
            raise HTTPException(status_code=404, detail="unknown credential")
        return {"status": "ok"}

    @api.get("/api/knowledge")
    def knowledge(env_id: str = "") -> dict[str, Any]:
        """知识 = 能力清单：一章 = 一个 Provider。"""
        return {
            "env_id": env_id or "capabilities",
            "index": index_markdown(app.catalog),
            "chapters": catalog_chapters(app.catalog),
        }

    @api.get("/api/knowledge/coverage")
    def knowledge_coverage(run_id: str = "", env_id: str = "") -> dict[str, Any]:
        events = app.store.read(run_id=run_id) if run_id else []
        return catalog_coverage(app.catalog, events)

    @api.get("/api/knowledge/{env_id}/{chapter}")
    def knowledge_chapter(env_id: str, chapter: str) -> dict[str, Any]:
        return {
            "env_id": env_id,
            "file": chapter,
            "content": chapter_markdown(app.catalog, chapter),
        }

    @api.get("/api/skills")
    def skills() -> Any:
        return {"skills": []}

    @api.post("/api/skills")
    @api.delete("/api/skills/{name}")
    def skills_write(**_: Any) -> dict[str, Any]:
        return {"status": "unsupported", "effect": ""}

    # ---- SPA：把 ui-admin/dist 挂在最后，未命中的路径回落 index.html ----
    dist = Path(__file__).resolve().parents[3] / "ui-admin" / "dist"
    if (dist / "index.html").is_file():
        #: API 前缀；未命中必须 404，不能回落 SPA，
        #: 否则前端拼错接口会静默拿到 200 text/html。
        reserved = ("api/", "requests/", "jobs/", "capabilities", "healthz", "sessions/")

        @api.get("/{full_path:path}")
        def spa(full_path: str) -> Any:
            if full_path.startswith(reserved):
                raise HTTPException(status_code=404, detail="unknown endpoint")
            candidate = (dist / full_path).resolve()
            if full_path and candidate.is_file() and str(candidate).startswith(str(dist.resolve())):
                return FileResponse(candidate)
            return FileResponse(dist / "index.html")

    return api


def _open_approval(events: list[Any]) -> str:
    for event in events:
        if event.type.value != "approval.requested":
            continue
        token = str(event.payload.get("token") or "")
        if token and not any(
            other.type.value == "approval.received" and other.payload.get("token") == token for other in events
        ):
            return token
    return ""


def _session_of(events: list[Any]) -> str:
    return events[0].session_id if events else "s_main"


def _resume_parent_job(app: PesApp, run_id: str) -> None:
    if app.job_executor is None:
        return
    session_id = _session_of(app.store.read(run_id=run_id))
    if not session_id.startswith("job:"):
        return
    job_id = session_id.removeprefix("job:").strip()
    if job_id:
        app.job_executor.resume_async(job_id)


def _outcome_payload(outcome: PesOutcome) -> dict[str, Any]:
    payload = _view_payload(outcome.view)
    payload["status"] = outcome.status
    if outcome.approval_id:
        payload["approval_id"] = outcome.approval_id
    if outcome.question:
        payload["question"] = outcome.question
    return payload


def _view_payload(view: Any) -> dict[str, Any]:
    return {
        "request_id": view.request_id,
        "session_id": view.session_id,
        "status": view.status,
        "plan_version": view.plan_version,
        "plan_digest": view.plan_digest,
        "stages": view.stages,
        "steps": {
            key: {
                "tool": step.tool,
                "status": step.status,
                "verification": step.verification,
                "error_code": step.error_code,
                "attempts": step.attempts,
                "decision": step.decision,
                "observations": step.observations,
                "artifacts": list(step.artifacts),
            }
            for key, step in view.steps.items()
        },
        "step_order": view.step_order,
        "summary": view.summary,
        "approvals": view.approvals,
        "writebacks": view.writebacks,
        "models_by_stage": view.models_by_stage(),
        "degraded": view.degraded,
        "revisions": view.revised,
        "failure_reason": view.failure_reason,
        "plan_attempts": view.plan_attempts,
        "plan_rejections": view.plan_rejections,
        "artifacts": view.artifacts,
        "budget": view.budget,
        "illegal_transitions": view.illegal,
    }


def _spa_index() -> Path | None:
    """前端的 `index.html`（构建产物存在才有）。"""
    index = Path(__file__).resolve().parents[3] / "ui-admin" / "dist" / "index.html"
    return index if index.is_file() else None
