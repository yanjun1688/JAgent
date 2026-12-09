"""PES 装配根 + HTTP 面。

装配顺序与 V8 的 `wiring.build_app` 一致（配置/事件库/产物/注册表/模型），
差别只有两处：

* **每请求一个 Writer + World**（I4：请求间零共享可变状态）；
* 编排走 `PesPipeline`，不经过 V8 的 `session/runner`。

V8 的 `api/app.py` 保持不动，两套服务可以同时跑。
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel

from ..adapters.mcp import discover_mcp_tools, mcp_servers_from_config
from ..agent.model import from_env
from ..config import Config, load_config, load_mcp_servers
from ..harness.artifacts import ArtifactStore
from ..harness.registry import build_tool_registry
from ..harness.store import EventStore
from ..ports import ModelPort, NoModel
from .capability import CapabilityCatalog
from .pipeline import PesOutcome, PesPipeline, PipelineDeps, RequestSpec
from .projection import project
from .providers import DirectoryProvider, LocalToolProvider, McpToolProvider, SubAgentProvider
from .state import PesState
from .types import CommitmentPolicy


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

    def close(self) -> None:
        self.store.close()
        self.state.close()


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

    mcp_bundles = []
    if with_mcp:
        try:
            servers = mcp_servers_from_config(load_mcp_servers(), env_map)
            mcp_bundles = discover_mcp_tools(servers)
        except Exception:  # 外部工具源不可用不该阻止服务起来
            mcp_bundles = []
    registry = build_tool_registry(workspace, protect=config.protect, external_bundles=mcp_bundles)

    providers: list[Any] = [LocalToolProvider(registry)]
    for server in load_mcp_servers() if with_mcp else ():
        provider = McpToolProvider(registry, namespace=server.name)
        if provider._tools():  # noqa: SLF001 - 该 Provider 自检有无该命名空间的工具
            providers.append(provider)
    providers.append(DirectoryProvider(root / "providers"))
    providers.append(SubAgentProvider())  # F1 扩展口：默认空
    catalog = CapabilityCatalog.from_providers(providers)

    if model is None:
        model = from_env(env_map) or NoModel()
    model_name = env_map.get("LLM_MODEL_NAME") or env_map.get("JAGENT_LLM_MODEL") or ""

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
    )
    return PesApp(
        root=root,
        config=config,
        store=store,
        state=state,
        registry=registry,
        catalog=catalog,
        model=model,
        pipeline=PesPipeline(deps=deps),
        model_name=model_name,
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
    approval_id: str
    decision: str
    delta: str = ""


class AnswerIn(BaseModel):
    text: str


class CancelIn(BaseModel):
    reason: str = "user cancelled"


def create_app(app: PesApp) -> FastAPI:  # noqa: C901 - 10 个端点集中注册，拆文件反而增加跳转
    api = FastAPI(title="JAgent PES", docs_url=None, openapi_url=None)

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
        events = app.store.read(run_id=request_id)
        if not events:
            raise HTTPException(status_code=404, detail="unknown request")
        return {
            "request_id": request_id,
            "events": [
                {"seq": e.seq, "type": e.type.value, "stage": e.payload.get("stage", ""), "payload": e.payload}
                for e in events
            ],
        }

    @api.post("/requests/{request_id}/answer")
    def answer(request_id: str, payload: AnswerIn) -> dict[str, Any]:
        try:
            outcome = app.pipeline.answer(request_id, text=payload.text)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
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
        return _outcome_payload(outcome)

    @api.post("/requests/{request_id}/cancel")
    def cancel(request_id: str, payload: CancelIn | None = None) -> dict[str, Any]:
        app.pipeline.cancel(request_id, (payload.reason if payload else "user cancelled"))
        view = project(app.store.read(run_id=request_id))
        return _view_payload(view)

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
        return json.dumps(app.state.read_back(request_id), ensure_ascii=False, indent=2)

    return api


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
