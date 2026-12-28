"""领域资源 HTTP 路由注册（记忆、技能包、MCP 环境、凭据与能力知识）。"""

from __future__ import annotations

import time
from typing import TYPE_CHECKING, Any

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel

from .adapters.mcp import MCPClient
from .knowledge import chapter_markdown, index_markdown
from .knowledge import chapters as catalog_chapters
from .knowledge import coverage as catalog_coverage

if TYPE_CHECKING:
    from .wiring import PesApp


class EnvironmentIn(BaseModel):
    """前端 `EnvironmentUpsert`：`base_url` 是 MCP 端点，`auth.value` 是凭据。"""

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


def _register_memory_routes(api: FastAPI, app: PesApp) -> None:  # noqa: C901 - 路由集中注册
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


def _register_skill_routes(api: FastAPI, app: PesApp) -> None:  # noqa: C901 - 路由集中注册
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


def _register_env_and_credential_routes(api: FastAPI, app: PesApp) -> None:  # noqa: C901 - 路由集中注册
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
            with MCPClient(
                server.url,
                server.api_key,
                auth_type=server.auth_type,
                headers=server.headers,
                resolved_auth=server.resolved_auth,
            ) as client:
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
            msg = str(exc) or exc.__class__.__name__
            for secret in (
                server.api_key,
                server.resolved_auth.secret if server.resolved_auth is not None else "",
            ):
                if secret:
                    msg = msg.replace(secret, "***")
            return {
                "ok": False,
                "env_id": env_id,
                "tools_count": 0,
                "latency_ms": elapsed_ms,
                "error": msg,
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


def _register_knowledge_routes(api: FastAPI, app: PesApp) -> None:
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


def register_domain_routes(api: FastAPI, app: PesApp) -> None:
    """注册记忆、技能包、MCP 环境、凭据与能力知识路由。"""
    _register_memory_routes(api, app)
    _register_skill_routes(api, app)
    _register_env_and_credential_routes(api, app)
    _register_knowledge_routes(api, app)
