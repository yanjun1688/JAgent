"""MCP 环境与共享凭据 HTTP 路由。"""

from __future__ import annotations

import time
from typing import Any

from fastapi import APIRouter, FastAPI, HTTPException
from pydantic import BaseModel

from .adapters.mcp import MCPClient


class EnvironmentIn(BaseModel):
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


def _register_env_crud_routes(router: APIRouter, app: Any) -> None:
    @router.get("/api/environments")
    def environments() -> dict[str, Any]:
        return {"environments": app.environments.rows(), "active": app.environments.active()}

    def _upsert(env_id: str, payload: EnvironmentIn) -> dict[str, Any]:
        key = (payload.env_id or env_id or payload.name).strip()
        if not key:
            raise HTTPException(status_code=400, detail="env_id 不能为空")
        url = (payload.base_url or "").strip()
        if url and not url.startswith(("http://", "https://")):
            raise HTTPException(status_code=400, detail="base_url 必须是 http(s):// 开头")
        try:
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
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        app.reload()
        return {"status": "ok"}

    @router.post("/api/environments")
    def environment_create(payload: EnvironmentIn) -> dict[str, Any]:
        return _upsert("", payload)

    @router.put("/api/environments/{env_id}")
    def environment_put(env_id: str, payload: EnvironmentIn) -> dict[str, Any]:
        _upsert(env_id, payload)
        key = (payload.env_id or env_id or payload.name).strip()
        return {"status": "ok", "environment": app.environments.row_of(key)}

    @router.delete("/api/environments/{env_id}")
    def environment_delete(env_id: str) -> dict[str, Any]:
        if not app.environments.delete(env_id):
            raise HTTPException(status_code=404, detail="unknown environment")
        app.reload()
        return {"status": "ok"}


def _register_env_action_routes(router: APIRouter, app: Any) -> None:
    @router.post("/api/environments/{env_id}/activate")
    def environment_activate(env_id: str) -> dict[str, Any]:
        if not app.environments.set_enabled(env_id, True):
            raise HTTPException(status_code=404, detail="unknown environment")
        app.reload()
        return {"status": "ok", "env_id": env_id, "enabled": True}

    @router.post("/api/environments/{env_id}/deactivate")
    def environment_deactivate_one(env_id: str) -> dict[str, Any]:
        if not app.environments.set_enabled(env_id, False):
            raise HTTPException(status_code=404, detail="unknown environment")
        app.reload()
        return {"status": "ok", "env_id": env_id, "enabled": False}

    @router.post("/api/environments/deactivate")
    def environment_deactivate() -> dict[str, Any]:
        app.environments.disable_all()
        app.reload()
        return {"status": "ok"}

    @router.post("/api/environments/{env_id}/ping")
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
            with MCPClient(
                server.url,
                server.api_key,
                auth_type=server.auth_type,
                headers=server.headers,
                resolved_auth=server.resolved_auth,
            ) as client:
                client.initialize(timeout=5.0)
                tools = client.list_tools(timeout=5.0)
            return {
                "ok": True,
                "env_id": env_id,
                "tools_count": len(tools),
                "latency_ms": int((time.monotonic() - t0) * 1000),
                "error": "",
            }
        except Exception as exc:  # noqa: BLE001
            msg = str(exc) or exc.__class__.__name__
            for sec in (server.api_key, server.resolved_auth.secret if server.resolved_auth is not None else ""):
                if sec:
                    msg = msg.replace(sec, "***")
            return {
                "ok": False,
                "env_id": env_id,
                "tools_count": 0,
                "latency_ms": int((time.monotonic() - t0) * 1000),
                "error": msg,
            }


def _register_credential_routes(router: APIRouter, app: Any) -> None:
    @router.get("/api/credentials")
    def credentials_list() -> dict[str, Any]:
        return {"credentials": app.credentials.rows(usage_map=app.environments.credential_usage())}

    def _upsert(cred_id: str, payload: CredentialIn) -> dict[str, Any]:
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
        return {
            "status": "ok",
            "credential": app.credentials.row_of(key, usage_map=app.environments.credential_usage()),
        }

    @router.post("/api/credentials")
    def credential_create(payload: CredentialIn) -> dict[str, Any]:
        return _upsert("", payload)

    @router.put("/api/credentials/{cred_id}")
    def credential_put(cred_id: str, payload: CredentialIn) -> dict[str, Any]:
        return _upsert(cred_id, payload)

    @router.delete("/api/credentials/{cred_id}")
    def credential_delete(cred_id: str) -> dict[str, Any]:
        used_by = app.environments.credential_usage().get(cred_id, [])
        if used_by:
            raise HTTPException(status_code=409, detail=f"凭据正被 MCP 服务引用：{', '.join(used_by)}")
        if not app.credentials.delete(cred_id):
            raise HTTPException(status_code=404, detail="unknown credential")
        return {"status": "ok"}


def register_domain_routes(api: FastAPI, app: Any) -> None:
    router = APIRouter(tags=["domain"])
    _register_env_crud_routes(router, app)
    _register_env_action_routes(router, app)
    _register_credential_routes(router, app)
    api.include_router(router)
