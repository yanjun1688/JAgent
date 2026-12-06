"""JAgent v8 · HTTP 产品面。

只暴露网页需要的几个 JSON 接口，所有文案都按「人话」返回：
不暴露事件、token、错误堆栈或内部术语。多会话（D-034，缺省 s_main），不做多用户鉴权。
"""

from __future__ import annotations

import asyncio
import json
import logging
import queue as _queue
import threading
import time
from collections.abc import AsyncIterator, Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Any

from fastapi import FastAPI, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from pydantic import BaseModel

from ..adapters.mcp import McpServer
from ..app.outcome import TurnOutcome
from ..assessment import assess as assess_run
from ..assessment import load_assessment
from ..audit import run_verification
from ..console import console_view
from ..contracts import EventType, Result, RunStateError, RunStatus, payload_run_id
from ..conversation import session_messages as project_session_messages
from ..environments import (
    ENV_ID_RE,
    AuthSpec,
    EnvironmentError,
    EnvRecord,
    active_env_id,
    delete_environment,
    load_environments,
    masked_view,
    save_environment,
    set_active,
)
from ..export import build_export
from ..flow import topology
from ..knowledge import coverage as knowledge_coverage
from ..knowledge import list_chapters, read_chapter, read_index
from ..knowledge import update_env as knowledge_update
from ..metrics import run_metrics, session_metrics, session_summaries
from ..skills import NAME_RE, SkillError, discover_skills, install_skill, remove_skill
from ..standards import (
    STANDARD_ID_RE,
    StandardAssertion,
    StandardError,
    StandardRecord,
    compare_reports,
    delete_standard,
    evaluate_run,
    load_signed_verdicts,
    load_standards,
    record_signed_verdicts,
    save_standard,
)
from ..standards_doc import StandardsDocError
from ..standards_doc import delete_doc as delete_standards_doc
from ..standards_doc import get_doc as get_standards_doc
from ..standards_doc import list_docs as list_standards_docs
from ..standards_doc import save_doc as save_standards_doc
from ..test_report import build_report
from ..testplatform.api import register_test_platform_routes
from ..testplatform.designer import ModelQuotaExceededError
from ..testplatform.llm_common import LLMJsonError, ModelUnavailableError
from ..testplatform.specs import SpecError as SpecMetaError
from ..testplatform.specs import get_spec as get_spec_meta
from ..timeline import (
    build_timeline,
    run_verdict_label,
    step_statuses,
    timeline_nodes,
    verification_summary,
)
from ..verdicts import build_verdicts
from .bootstrap import build_app_for_http
from .logsink import LogEntry, LogSink

if TYPE_CHECKING:
    from ..wiring import App

logger = logging.getLogger(__name__)

#: 单文件网页；不依赖任何外部 CDN，离线可用。
STATIC_FILE = Path(__file__).parent / "static" / "index.html"

#: 构建好的控制面板。路径从本文件推出来，不依赖启动时的工作目录。
PACKAGE_ROOT = Path(__file__).resolve().parents[2]
UI_DIST = PACKAGE_ROOT / "ui-admin" / "dist"

WAITING_HUMAN_TEXT = "这一步需要你确认，确认后我继续。"
SERVER_ERROR_TEXT = "服务出错了，请重试"

#: 安装/移除串行化（D-084）：本地单用户，防两个请求同时写 skills 根。
_SKILLS_LOCK = threading.Lock()

#: 环境档案串行化（M1）：本地单用户，防两个请求同时写 environments 根。
_ENVIRONMENTS_LOCK = threading.Lock()

#: 标准档案串行化（M5/W3）：本地单用户，防两个请求同时写 standards 根。
_STANDARDS_LOCK = threading.Lock()


def _sse_line(entry: LogEntry) -> str:
    payload = json.dumps(
        {
            "id": entry.id,
            "at": entry.at,
            "level": entry.level,
            "logger": entry.logger,
            "message": entry.message,
        },
        ensure_ascii=False,
    )
    return f"data: {payload}\n\n"


#: SSE 空闲心跳间隔（秒）：无新日志时发注释行，防中间层断连。
_SSE_HEARTBEAT_S = 15.0


async def sse_stream(
    sink: LogSink,
    *,
    after: int = -1,
    max_events: int | None = None,
) -> AsyncIterator[str]:
    """SSE 推流生成器：先回放存量（``after`` 之后），再实时推送每一行。

    日志落地即推（logsink 订阅广播），面板不再轮询。无新日志时按
    ``_SSE_HEARTBEAT_S`` 发心跳注释行。``max_events`` 是有界模式
    （测试/巡检用）：推满即收流；缺省无限流，客户端断开时反注册订阅。
    """
    sent = 0
    q = sink.subscribe()
    try:
        entries, cursor = sink.since(after)
        for entry in entries:
            yield _sse_line(entry)
            sent += 1
            if max_events is not None and sent >= max_events:
                return
        while True:
            try:
                entry = await asyncio.to_thread(q.get, timeout=_SSE_HEARTBEAT_S)
            except _queue.Empty:
                yield ": ping\n\n"
                continue
            if entry.id <= cursor:
                continue  # 订阅先于回放：重叠部分跳过，不重不漏
            cursor = entry.id
            yield _sse_line(entry)
            sent += 1
            if max_events is not None and sent >= max_events:
                return
    finally:
        sink.unsubscribe(q)


class ChatRequest(BaseModel):
    text: str = ""
    answers: dict[str, str] | None = None
    #: 多对话（D-034）：缺省走 s_main（向后兼容）；新会话先 POST /api/sessions。
    session_id: str = ""


class DecisionRequest(BaseModel):
    decision: str = ""
    comment: str = ""


class CancelRequest(BaseModel):
    reason: str = ""


class SkillInstallRequest(BaseModel):
    repo: str = ""
    skill: str = ""


class EnvAuthRequest(BaseModel):
    type: str = "none"
    value: str = ""


class EnvUpsertRequest(BaseModel):
    env_id: str = ""
    name: str = ""
    base_url: str = ""
    auth: EnvAuthRequest = EnvAuthRequest()
    headers: dict[str, str] = {}
    tls_allow_self_signed: bool = False
    note: str = ""


class StandardAssertionRequest(BaseModel):
    predicate: str = ""
    step_id: str = ""
    field: str = ""
    expected: Any = None
    #: 绑接口（"GET /api/v1/products"）；与 step_id 二选一，绑接口才能跨运行复用。
    operation: str = ""


class StandardUpsertRequest(BaseModel):
    standard_id: str = ""
    env_id: str = ""
    scene: str = ""
    business: str = ""
    assertion: StandardAssertionRequest = StandardAssertionRequest()
    source_run_id: str = ""
    note: str = ""
    #: 编辑时可显式切状态（active/disabled）；缺省 = 保持原状态。
    status: str | None = None
    #: 版本；缺省会自增（新建=1，编辑=旧版本+1）。
    version: int | None = None


class VerdictsRequest(BaseModel):
    run_id: str = ""
    entries: list[dict[str, Any]] = []


class StandardBulkRequest(BaseModel):
    """从文档候选批量建标准（用户已确认的候选）。"""

    spec_id: str = ""
    candidates: list[dict[str, Any]] = []


class StandardsDocRequest(BaseModel):
    """判定标准文档：内容是人话（markdown），不是机器断言。"""

    content: str = ""


def _record_from_request(env_id: str, payload: EnvUpsertRequest, *, status: str) -> EnvRecord:
    """请求模型 → 档案实体：env_id 以路径/显式入参为权威；校验交给存储层。"""
    return EnvRecord(
        env_id=env_id,
        name=payload.name.strip(),
        base_url=payload.base_url.strip(),
        auth=AuthSpec(type=payload.auth.type.strip(), value=payload.auth.value),
        headers=dict(payload.headers),
        tls_allow_self_signed=payload.tls_allow_self_signed,
        note=payload.note,
        status=status,
    )


def _standard_from_request(
    standard_id: str, payload: StandardUpsertRequest, *, status: str, version: int = 1
) -> StandardRecord:
    """请求模型 → 标准实体：id 以路径/显式入参为权威；status 缺省保持原值。"""
    return StandardRecord(
        standard_id=standard_id,
        env_id=payload.env_id.strip(),
        scene=payload.scene.strip(),
        business=payload.business.strip(),
        assertion=StandardAssertion(
            predicate=payload.assertion.predicate.strip(),
            step_id=payload.assertion.step_id.strip(),
            field=payload.assertion.field.strip(),
            expected=payload.assertion.expected,
            operation=payload.assertion.operation.strip(),
        ),
        source_run_id=payload.source_run_id.strip(),
        note=payload.note.strip(),
        status=payload.status if payload.status in ("active", "disabled") else status,
        version=version,
    )


def _standard_from_candidate(spec_id: str, env_id: str, item: dict[str, Any]) -> StandardRecord:
    """候选 → 标准实体：来源记 spec（可追溯），状态 active（用户已勾选确认）。"""
    assertion = item.get("assertion")
    if not isinstance(assertion, dict):
        raise ValueError("candidate.assertion 必须是对象")
    return StandardRecord(
        standard_id=str(item.get("standard_id") or "").strip(),
        env_id=env_id,
        scene=str(item.get("scene") or "").strip(),
        business=str(item.get("business") or "").strip(),
        assertion=StandardAssertion(
            predicate=str(assertion.get("predicate") or "").strip(),
            step_id=str(assertion.get("step_id") or "").strip(),
            field=str(assertion.get("field") or "").strip(),
            expected=assertion.get("expected"),
            operation=str(assertion.get("operation") or "").strip(),
        ),
        source_run_id=f"spec:{spec_id}",
        note="从接口文档生成；请确认",
        status="active",
        version=1,
    )


def create_app(  # noqa: C901 - 15 个路由闭包在此注册（装配已移出到 bootstrap）；路由拆分属后续
    *,
    root: str | Path,
    app: App | None = None,
    model: Any = None,
    mcp_servers: Sequence[McpServer] | None = None,
) -> FastAPI:
    """给网页建一个 FastAPI 应用：注册路由，不负责装配。

    `app` 传入已装配的 App 时直接复用；否则委托 `bootstrap.build_app_for_http`
    按 `root` 装配（默认模板/规则，离线可跑）。装配不在这个模块里做——本层只
    是把 HTTP 请求接到业务入口、把结果转成人话。
    """
    app_obj = app if app is not None else build_app_for_http(root, model=model, mcp_servers=mcp_servers)

    api = FastAPI(title="JAgent", version="8", docs_url=None, redoc_url=None, openapi_url=None)
    api.state.jagent = app_obj
    # 进程日志环形窗口（运维观测，不是事件）：__main__ 用 attach() 接进
    # Python logging，端点只读；测试可直接往里写（见 tests/v8/test_api_logs.py）。
    api.state.log_sink = LogSink()

    @api.exception_handler(RequestValidationError)
    async def _bad_request(_request: Request, _exc: RequestValidationError) -> JSONResponse:
        return _error(400, "我没看懂这条请求，请换个说法再试。")

    @api.exception_handler(Exception)
    async def _unhandled(_request: Request, _exc: Exception) -> JSONResponse:
        # 堆栈只留在服务端（含日志窗口）；前端只看到一句可重试的话。
        logger.exception("unhandled error on %s", _request.url.path)
        return _error(500, SERVER_ERROR_TEXT)

    @api.get("/healthz")
    def healthz() -> dict[str, bool]:
        return {"ok": True}

    @api.post("/chat")
    def chat(payload: ChatRequest) -> JSONResponse:
        text = (payload.text or "").strip()
        if not text:
            return _error(400, "请先输入你想让我做的事。")
        session = app_obj.stack_for(payload.session_id or None).session
        logger.info("chat turn start session=%s chars=%d", session.session_id, len(text))
        outcome = session.handle_turn(text, payload.answers)
        logger.info(
            "chat turn done session=%s status=%s run=%s",
            session.session_id,
            outcome.status,
            outcome.run_id or "-",
        )
        approval = None
        if outcome.status == RunStatus.WAITING_HUMAN and outcome.run_id:
            run = app_obj.world.snapshot().runs.get(outcome.run_id)
            approval = run.approval if run is not None else None
        body = _turn_payload(outcome, approval)
        body["session_id"] = session.session_id
        return JSONResponse(body)

    @api.post("/api/sessions")
    def create_session() -> JSONResponse:
        # D-034：新建对话。创建即注册组件栈；首条消息落事件前不出现在列表。
        return JSONResponse({"session_id": app_obj.create_session()})

    @api.get("/api/sessions")
    def list_sessions() -> JSONResponse:
        return JSONResponse({"sessions": session_summaries(app_obj.store.read())})

    @api.get("/api/sessions/{session_id}/messages")
    def session_messages(session_id: str, limit: int = Query(200, ge=1, le=1000)) -> JSONResponse:
        """会话消息（只读投影）：对话页刷新/切任务时把历史接回来。"""

        return JSONResponse({"messages": project_session_messages(app_obj.store.read(), session_id, limit)})

    # ------------------------------------------------------------------ #
    # 技能管理（D-084）：live 扫描 + 安装/移除。生效语义 = 下一轮对话（planner
    # 每次 plan() 现场扫描磁盘），无需重启；GET 是 live 的，执行链没有冻结面。
    # ------------------------------------------------------------------ #

    @api.get("/api/skills")
    def list_skills() -> JSONResponse:
        scan = discover_skills(app_obj.root / "skills")
        rows: list[dict[str, Any]] = [
            {"name": info.name, "description": info.description, "status": "ok"} for info in scan.valid
        ]
        rows += [
            {"name": item.name, "description": "", "status": "invalid", "reason": item.reason} for item in scan.invalid
        ]
        return JSONResponse({"skills": rows})

    @api.post("/api/skills")
    def add_skill(payload: SkillInstallRequest) -> JSONResponse:
        repo = payload.repo.strip()
        skill = payload.skill.strip()
        if not repo or not skill:
            return _error(400, "需要 repo 与 skill 两个参数（如 vercel-labs/skills + find-skills）。")
        if not NAME_RE.match(skill):
            return _error(400, "skill 名只允许小写字母/数字/下划线/连字符。")
        skills_root = app_obj.root / "skills"
        if (skills_root / skill).exists():
            return _error(409, f"skill {skill} 已存在；先移除再安装。")
        with _SKILLS_LOCK:
            try:
                info = install_skill(skills_root, repo, skill)
            except SkillError as exc:
                return _error(502, f"安装失败：{exc}")
        return JSONResponse(
            {
                "status": "installed",
                "skill": {"name": info.name, "description": info.description},
                "effect": "下一轮对话生效，无需重启。",
            }
        )

    @api.delete("/api/skills/{name}")
    def delete_skill(name: str) -> JSONResponse:
        if not NAME_RE.match(name):
            return _error(400, "skill 名只允许小写字母/数字/下划线/连字符。")
        skills_root = app_obj.root / "skills"
        if not (skills_root / name).is_dir():
            return _error(404, f"没有找到 skill {name}。")
        with _SKILLS_LOCK:
            remove_skill(skills_root, name)
        return JSONResponse({"status": "removed", "effect": "下一轮对话生效，无需重启。"})

    # ------------------------------------------------------------------ #
    # 被测环境管理（M1，PRD 原则 7）：CRUD + 激活绑定。管理面只碰数据根文件；
    # 返回是脱敏视图（auth 值恒 ***）——凭据唯一出口在 environments.resolve。
    # 生效语义由工具装配承载（M2）：绑定变更在下一个 run 生效，无热切换。
    # ------------------------------------------------------------------ #

    def _env_data_root() -> Path:
        """环境档案的数据根（``environments/`` 的父目录）——load/save 系列自己拼子目录。"""
        return app_obj.root

    @api.get("/api/environments")
    def list_environments() -> JSONResponse:
        with _ENVIRONMENTS_LOCK:
            scan = load_environments(_env_data_root())
            active = active_env_id(_env_data_root())
        rows: list[dict[str, Any]] = [
            dict(masked_view(record), status="ok" if record.status == "active" else record.status)
            for record in scan.valid
        ]
        rows += [{"env_id": item.env_id, "status": "invalid", "reason": item.reason} for item in scan.invalid]
        return JSONResponse({"environments": rows, "active": active})

    @api.post("/api/environments")
    def add_environment(payload: EnvUpsertRequest) -> JSONResponse:
        env_id = payload.env_id.strip()
        if not ENV_ID_RE.match(env_id) or env_id.startswith("_"):
            return _error(400, "环境名只允许小写字母/数字/下划线/连字符，且不能以下划线开头。")
        with _ENVIRONMENTS_LOCK:
            if any(item.env_id == env_id for item in load_environments(_env_data_root()).valid):
                return _error(409, f"环境 {env_id} 已存在；先删除或改用其他名字。")
            try:
                save_environment(
                    _env_data_root(),
                    _record_from_request(env_id, payload, status="active"),
                )
            except EnvironmentError as exc:
                return _error(400, str(exc))
        return JSONResponse({"status": "created", "env_id": env_id, "effect": "激活后对被测目标生效。"})

    @api.put("/api/environments/{env_id}")
    def update_environment(env_id: str, payload: EnvUpsertRequest) -> JSONResponse:
        if not ENV_ID_RE.match(env_id):
            return _error(400, "环境名只允许小写字母/数字/下划线/连字符。")
        with _ENVIRONMENTS_LOCK:
            existing = [item for item in load_environments(_env_data_root()).valid if item.env_id == env_id]
            if not existing:
                return _error(404, f"没有找到环境 {env_id}。")
            try:
                save_environment(
                    _env_data_root(),
                    _record_from_request(env_id, payload, status=existing[0].status),
                )
            except EnvironmentError as exc:
                return _error(400, str(exc))
        return JSONResponse({"status": "updated", "env_id": env_id})

    @api.delete("/api/environments/{env_id}")
    def remove_environment(env_id: str) -> JSONResponse:
        with _ENVIRONMENTS_LOCK:
            try:
                delete_environment(_env_data_root(), env_id)
            except EnvironmentError as exc:
                return _error(404, str(exc))
        return JSONResponse({"status": "deleted", "env_id": env_id, "effect": "软删：档案保留，历史可查。"})

    @api.post("/api/environments/{env_id}/activate")
    def activate_environment(env_id: str) -> JSONResponse:
        with _ENVIRONMENTS_LOCK:
            try:
                set_active(_env_data_root(), env_id)
            except EnvironmentError as exc:
                status = 404 if "不存在" in str(exc) else 400
                return _error(status, str(exc))
        app_obj.refresh_environment()
        return JSONResponse({"status": "activated", "env_id": env_id, "effect": "下一次执行即用新被测目标。"})

    @api.post("/api/environments/deactivate")
    def deactivate_environment() -> JSONResponse:
        with _ENVIRONMENTS_LOCK:
            set_active(_env_data_root(), None)
        app_obj.refresh_environment()
        return JSONResponse({"status": "deactivated", "effect": "已取消绑定；http 调用将如实报未绑定。"})

    # ------------------------------------------------------------------ #
    # 标准库（M5/W3）：CRUD + run 求值 + 重跑差异 + 签发留痕。
    # 求值是纯投影（事件流只读、零模型）；标准命中是评估事实，UI 不借
    # "已验证"措辞；签发留痕落数据根文件（D-088 裁决，memory.md 先例）。
    # ------------------------------------------------------------------ #

    def _standards_root() -> Path:
        return app_obj.root

    @api.get("/api/standards")
    def list_standards() -> JSONResponse:
        with _STANDARDS_LOCK:
            scan = load_standards(_standards_root())
        rows: list[dict[str, Any]] = [
            dict(record.to_json(), status="ok" if record.status == "active" else record.status) for record in scan.valid
        ]
        rows += [{"standard_id": item.standard_id, "status": "invalid", "reason": item.reason} for item in scan.invalid]
        return JSONResponse({"standards": rows})

    @api.post("/api/standards")
    def add_standard(payload: StandardUpsertRequest) -> JSONResponse:
        standard_id = payload.standard_id.strip()
        if not STANDARD_ID_RE.match(standard_id) or standard_id.startswith("_"):
            return _error(400, "标准 ID 只允许小写字母/数字/下划线/连字符，且不能以下划线开头。")
        with _STANDARDS_LOCK:
            if any(item.standard_id == standard_id for item in load_standards(_standards_root()).valid):
                return _error(409, f"标准 {standard_id} 已存在；先删除或改用其他名字。")
            try:
                save_standard(
                    _standards_root(),
                    _standard_from_request(standard_id, payload, status="active", version=payload.version or 1),
                )
            except StandardError as exc:
                return _error(400, str(exc))
        return JSONResponse({"status": "created", "standard_id": standard_id})

    @api.post("/api/standards/bulk")
    def add_standards_bulk(payload: StandardBulkRequest) -> JSONResponse:
        """批量建标准：候选已由用户在界面确认；重复跳过，非法的逐条报错。"""
        try:
            spec = get_spec_meta(_standards_root(), payload.spec_id)
        except SpecMetaError as exc:
            return _error(404, str(exc))
        env_id = str(spec.get("env_id") or "")
        created: list[str] = []
        skipped: list[str] = []
        failed: list[dict[str, str]] = []
        with _STANDARDS_LOCK:
            existing = {record.standard_id for record in load_standards(_standards_root()).valid}
            for item in payload.candidates:
                if not isinstance(item, dict):
                    failed.append({"standard_id": "", "reason": "候选必须是对象"})
                    continue
                try:
                    record = _standard_from_candidate(payload.spec_id, env_id, item)
                except (TypeError, ValueError) as exc:
                    failed.append({"standard_id": str(item.get("standard_id") or ""), "reason": str(exc)})
                    continue
                if record.standard_id in existing:
                    skipped.append(record.standard_id)
                    continue
                try:
                    save_standard(_standards_root(), record)
                except StandardError as exc:
                    failed.append({"standard_id": record.standard_id, "reason": str(exc)})
                    continue
                existing.add(record.standard_id)
                created.append(record.standard_id)
        return JSONResponse({"created": created, "skipped": skipped, "failed": failed})

    @api.get("/api/standard-docs")
    def standard_docs_list() -> JSONResponse:
        return JSONResponse({"docs": list_standards_docs(app_obj.root)})

    @api.get("/api/standard-docs/{name}")
    def standard_docs_get(name: str) -> JSONResponse:
        try:
            return JSONResponse({"doc": get_standards_doc(app_obj.root, name)})
        except StandardsDocError as exc:
            return _error(404, str(exc))

    @api.put("/api/standard-docs/{name}")
    def standard_docs_save(name: str, payload: StandardsDocRequest) -> JSONResponse:
        try:
            doc = save_standards_doc(app_obj.root, name, payload.content)
        except StandardsDocError as exc:
            return _error(400, str(exc))
        return JSONResponse({"status": "saved", "doc": doc})

    @api.delete("/api/standard-docs/{name}")
    def standard_docs_delete(name: str) -> JSONResponse:
        try:
            delete_standards_doc(app_obj.root, name)
        except StandardsDocError as exc:
            return _error(404, str(exc))
        return JSONResponse({"status": "deleted", "name": name})

    @api.put("/api/standards/{standard_id}")
    def update_standard(standard_id: str, payload: StandardUpsertRequest) -> JSONResponse:
        if not STANDARD_ID_RE.match(standard_id):
            return _error(400, "标准 ID 只允许小写字母/数字/下划线/连字符。")
        with _STANDARDS_LOCK:
            existing = [item for item in load_standards(_standards_root()).valid if item.standard_id == standard_id]
            if not existing:
                return _error(404, f"没有找到标准 {standard_id}。")
            try:
                save_standard(
                    _standards_root(),
                    _standard_from_request(
                        standard_id,
                        payload,
                        status=existing[0].status,
                        # 改标准默认升版本：结论才能归因到"哪一版"。
                        version=payload.version or existing[0].version + 1,
                    ),
                )
            except StandardError as exc:
                return _error(400, str(exc))
        return JSONResponse({"status": "updated", "standard_id": standard_id})

    @api.delete("/api/standards/{standard_id}")
    def remove_standard(standard_id: str) -> JSONResponse:
        with _STANDARDS_LOCK:
            try:
                delete_standard(_standards_root(), standard_id)
            except StandardError as exc:
                return _error(404, str(exc))
        return JSONResponse({"status": "deleted", "standard_id": standard_id, "effect": "软删：档案保留，历史可查。"})

    @api.get("/api/runs/{run_id}/standards")
    def evaluate_run_standards(run_id: str) -> JSONResponse:
        if app_obj.world.snapshot().runs.get(run_id) is None:
            return _error(404, "没有找到这次任务。")
        report = evaluate_run(_standards_root(), app_obj.store.read(run_id=run_id), run_id)
        return JSONResponse(
            {
                "run_id": report.run_id,
                "verdicts": [
                    {
                        "standard_id": verdict.standard_id,
                        "scene": verdict.scene,
                        "business": verdict.business,
                        "verdict": verdict.verdict,
                        "detail": verdict.detail,
                    }
                    for verdict in report.verdicts
                ],
            }
        )

    @api.get("/api/standards/compare")
    def compare_standards(current: str = "", previous: str = "") -> JSONResponse:
        for run_id in (current, previous):
            if app_obj.world.snapshot().runs.get(run_id) is None:
                return _error(404, f"没有找到任务 {run_id}。")
        current_report = evaluate_run(_standards_root(), app_obj.store.read(run_id=current), current)
        previous_report = evaluate_run(_standards_root(), app_obj.store.read(run_id=previous), previous)
        return JSONResponse(compare_reports(current_report, previous_report))

    @api.post("/api/standards/verdicts")
    def sign_verdicts(payload: VerdictsRequest) -> JSONResponse:
        if app_obj.world.snapshot().runs.get(payload.run_id) is None:
            return _error(404, "没有找到这次任务。")
        try:
            with _STANDARDS_LOCK:
                ledger = record_signed_verdicts(_standards_root(), payload.run_id, payload.entries)
        except StandardError as exc:
            return _error(400, str(exc))
        return JSONResponse({"status": "recorded", "entries": len(payload.entries), "total": len(ledger)})

    # ------------------------------------------------------------------ #
    # 知识档案（M7/W5）：读端点即投影再物化（纯投影，事件流只读）。
    # 资产地图 = 索引页；差集 = 已知路径中本次未触及（不冒充资产全集）。
    # ------------------------------------------------------------------ #

    def _knowledge_env(env_id: str) -> str | None:
        if env_id:
            return env_id
        active = active_env_id(app_obj.root)
        return active

    @api.get("/api/knowledge")
    def knowledge_page(env_id: str = "") -> JSONResponse:
        target = _knowledge_env(env_id)
        if not target:
            return _error(404, "没有激活的被测环境：先创建并激活环境，探索后知识档案会建立。")
        knowledge_update(app_obj.root, app_obj.store.read(), target, app_obj.shared.config.redact)
        index = read_index(app_obj.root, target)
        if index is None:
            return _error(404, "该环境还没有知识档案：探索一次后它会自动建立。")
        return JSONResponse({"env_id": target, "index": index, "chapters": list(list_chapters(app_obj.root, target))})

    @api.get("/api/knowledge/{env_id}/{name}")
    def knowledge_chapter(env_id: str, name: str) -> JSONResponse:
        content = read_chapter(app_obj.root, env_id, name)
        if content is None:
            return _error(404, "没有这个章节文件（名字受白名单限制）。")
        return JSONResponse({"env_id": env_id, "file": name, "content": content})

    @api.get("/api/knowledge/coverage")
    def knowledge_coverage_view(env_id: str = "", run_id: str = "") -> JSONResponse:
        target = _knowledge_env(env_id)
        if not target:
            return _error(404, "没有激活的被测环境。")
        if app_obj.world.snapshot().runs.get(run_id) is None:
            return _error(404, "没有找到这次任务。")
        return JSONResponse(knowledge_coverage(app_obj.root, target, app_obj.store.read(run_id=run_id)))

    @api.get("/api/runs/{run_id}/export")
    def export_run(run_id: str) -> JSONResponse:
        """导出投影（M6/W4）：一页结论 + 五段式证据包（纯投影，脱敏兜底在导出层）。"""
        if app_obj.world.snapshot().runs.get(run_id) is None:
            return _error(404, "没有找到这次任务。")
        bundle = build_export(
            app_obj.root,
            app_obj.store.read(run_id=run_id),
            run_id,
            app_obj.shared.config.redact,
            app_obj.shared.budget,
        )
        return JSONResponse(
            {"run_id": bundle.run_id, "one_pager": bundle.one_pager, "evidence_package": bundle.evidence_package}
        )

    @api.get("/api/standards/verdicts")
    def list_verdicts() -> JSONResponse:
        try:
            with _STANDARDS_LOCK:
                data = load_signed_verdicts(_standards_root())
        except StandardError as exc:
            return _error(409, str(exc))
        return JSONResponse({"verdicts": data})

    @api.post("/runs/{run_id}/decision")
    def decide(run_id: str, payload: DecisionRequest) -> JSONResponse:
        run = app_obj.world.snapshot().runs.get(run_id)
        if run is None:
            return _error(404, "没有找到这次任务。")
        decision = (payload.decision or "").strip()
        if decision not in ("approve", "reject"):
            return _error(400, "只能选择「同意」或「拒绝」。")
        if not run.approval:
            return _error(409, "这一步已经处理过了，不需要再确认。")
        logger.info(
            "approval decision run=%s decision=%s comment_chars=%d",
            run_id,
            decision,
            len(payload.comment or ""),
        )
        try:
            outcome = app_obj.session_for_run(run_id).resume_run(run_id, decision, comment=payload.comment or "")
        except KeyError:
            return _error(404, "没有找到这次任务。")
        except RunStateError:
            # 并发下可能被另一个请求抢先处理：对用户仍然是「已经处理过了」。
            return _error(409, "这一步已经处理过了，不需要再确认。")
        return JSONResponse(_turn_payload(outcome))

    @api.post("/runs/{run_id}/cancel")
    def cancel_run(run_id: str, payload: CancelRequest) -> JSONResponse:
        run = app_obj.world.snapshot().runs.get(run_id)
        if run is None:
            return _error(404, "没有找到这次任务。")
        logger.info("run cancel requested run=%s reason=%s", run_id, payload.reason or "")
        try:
            outcome = app_obj.session_for_run(run_id).cancel_run(run_id, reason=payload.reason or "用户取消")
        except RunStateError:
            # 终态（completed/failed）不可取消；对用户说清楚而不是 500。
            return _error(409, "这次任务已经结束，不能取消。")
        return JSONResponse(_turn_payload(outcome))

    @api.get("/runs/{run_id}")
    def get_run(run_id: str) -> JSONResponse:
        run = app_obj.world.snapshot().runs.get(run_id)
        if run is None:
            return _error(404, "没有找到这次任务。")
        result = run.result
        needs_human = run.status == RunStatus.WAITING_HUMAN or bool(run.approval)
        question = _pending_question(app_obj, run_id) if needs_human and not run.approval else None
        # 批准的对象必须可见：用户批的是"要执行什么"，不是一个 hash（红队 RT-H3）。
        approval = run.approval or {}
        return JSONResponse(
            {
                "status": run.status,
                "summary": result.summary if result is not None else "",
                "steps": [
                    {
                        "id": step.id,
                        "status": step.status,
                        "verification": step.verification,
                        "postcondition": step.postcondition,
                    }
                    for step in run.steps.values()
                ],
                "verification": _verification_payload(run),
                "needs_human": needs_human,
                "question": question,
                "approval": (
                    {
                        "step_id": approval.get("step_id", ""),
                        "what": approval.get("context") or approval.get("step_id", ""),
                    }
                    if approval
                    else None
                ),
            }
        )

    # ------------------------------------------------------------------ 面板 --
    # 只读的列表与增量事件流。路径统一挂在 /api 下，既避开已有的
    # /runs/{id}，也让 StaticFiles 挂到 / 时不会把这些接口吞掉。
    @api.get("/api/runs")
    def list_runs(limit: int = Query(50, ge=1, le=200)) -> JSONResponse:
        # 投影在另一线程被 Writer 改写：先持世界锁拍快照，再拼载荷（D-045）。
        snapshot = [(run.run_id, run.status, run.result) for run in app_obj.world.snapshot_runs()]
        # 一次扫描算完每条 run 的最后 seq：此前按 run 逐个 read() 会重复读全表
        # 并重复校验哈希链，run 一多就是 O(runs × events)。
        updated: dict[str, int] = {}
        last_at: dict[str, float] = {}
        test_verdicts: dict[str, str] = {}
        for event in app_obj.store.read():
            run_id = payload_run_id(event)
            if run_id is None:
                continue
            if event.seq > updated.get(run_id, 0):
                updated[run_id] = event.seq
            if event.at > last_at.get(run_id, 0.0):
                last_at[run_id] = event.at
            # 工具报告（test.run）里的测试结论：由代码从观测读，不靠模型转述。
            if event.type is EventType.STEP_FINISHED:
                observations = event.payload.get("observations")
                verdict = observations.get("status_verdict") if isinstance(observations, dict) else None
                if verdict == "failed":
                    test_verdicts[run_id] = "failed"
                elif verdict == "passed" and run_id not in test_verdicts:
                    test_verdicts[run_id] = "passed"
        rows: list[dict[str, Any]] = []
        for run_id, status, result in snapshot:
            rows.append(
                {
                    "run_id": run_id,
                    "status": status,
                    "summary": result.summary if result is not None else "",
                    "updated_seq": updated.get(run_id, 0),
                    # 统一执行记录需要可比较的时间：取这个 run 的最后一条事件。
                    "at": (
                        time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(last_at[run_id])) if run_id in last_at else ""
                    ),
                    # 空字符串 = 这次执行没有产生测试结论（不是"通过"）。
                    "test_verdict": test_verdicts.get(run_id, ""),
                }
            )
        rows.sort(key=lambda row: (row["updated_seq"], row["run_id"]), reverse=True)
        return JSONResponse({"runs": rows[:limit]})

    @api.get("/api/verdicts")
    def verdicts_list(
        env_id: str = Query(""),
        run_id: str = Query(""),
        limit: int = Query(500, ge=1, le=2000),
    ) -> JSONResponse:
        """结论出口（读模型）：标准求值 + 签发覆盖 + 旧 TestRun 投影。

        三个词：pass / fail / undecidable；basis 说明谁判的。
        不写事件、不调模型、不新增存储；损坏的签发账本按 409 拒绝（不静默当空账本）。
        """
        if run_id:
            if run_id not in app_obj.world.snapshot().runs:
                return _error(404, "没有找到这次执行。")
            events: list[Any] = list(app_obj.store.read(run_id=run_id))
            run_ids = [run_id]
        else:
            events = list(app_obj.store.read())
            run_ids = [run.run_id for run in app_obj.world.snapshot_runs()]
        try:
            payload = build_verdicts(
                app_obj.root,
                events=events,
                run_ids=run_ids,
                env_id=env_id or None,
                include_legacy=not bool(run_id),
                limit=limit,
            )
        except StandardError as exc:
            return _error(409, str(exc))
        payload["env_id"] = env_id
        payload["run_id"] = run_id
        return JSONResponse(payload)

    @api.get("/api/runs/{run_id}/test-report")
    def run_test_report(run_id: str) -> JSONResponse:
        """逐条证据：从本 run 引用的产物里取回测试报告（只读、不重算判定）。"""
        if run_id not in app_obj.world.snapshot().runs:
            return _error(404, "没有找到这次执行。")
        payload = build_report(
            app_obj.store.read(run_id=run_id),
            app_obj.executor.artifacts.get_text,
        )
        payload["run_id"] = run_id
        return JSONResponse(payload)

    @api.post("/api/runs/{run_id}/assess")
    def assess_run_documents(run_id: str) -> JSONResponse:
        """按「判定标准文档」判定：有文档让模型判断，没文档明说判不了。"""
        if run_id not in app_obj.world.snapshot().runs:
            return _error(404, "没有找到这次执行。")
        try:
            payload = assess_run(
                app_obj.root,
                app_obj.store.read(run_id=run_id),
                run_id,
                app_obj.shared.model,
                read_artifact=app_obj.executor.artifacts.get_text,
            )
        except ModelQuotaExceededError:
            return _error(503, "模型额度或鉴权已耗尽；真实 LLM 判断已停止，请更换模型/额度后重试。")
        except ModelUnavailableError:
            return _error(503, "没有可用的模型；真实 LLM 判断已停止。")
        except LLMJsonError as exc:
            return _error(502, f"模型返回的结构不可用：{exc}")
        return JSONResponse(payload)

    @api.get("/api/runs/{run_id}/assessment")
    def run_assessment(run_id: str) -> JSONResponse:
        if run_id not in app_obj.world.snapshot().runs:
            return _error(404, "没有找到这次执行。")
        stored = load_assessment(app_obj.root, run_id)
        if stored is None:
            return JSONResponse({"found": False, "run_id": run_id})
        return JSONResponse({"found": True, "assessment": stored})

    @api.get("/api/metrics/session")
    def metrics_session(session_id: str = Query("")) -> JSONResponse:
        # D-031 S2：会话级指标投影（纯派生，零采集）；可选按对话过滤（D-034）。
        events = app_obj.store.read()
        if session_id:
            events = [e for e in events if e.session_id == session_id]
        return JSONResponse(session_metrics(events))

    @api.get("/api/runs/{run_id}/metrics")
    def metrics_run(run_id: str) -> JSONResponse:
        if run_id not in app_obj.world.snapshot().runs:
            return _error(404, "没有找到这次任务。")
        return JSONResponse(run_metrics(app_obj.store.read(), run_id))

    @api.get("/api/runs/{run_id}/verify")
    def verify_run(run_id: str) -> JSONResponse:
        # D-032：LLM 的结论必须可对账——声称 vs 事件证据并列，problem 由纯投影算出。
        if run_id not in app_obj.world.snapshot().runs:
            return _error(404, "没有找到这次任务。")
        return JSONResponse(run_verification(app_obj.store.read(), run_id))

    @api.get("/api/runs/{run_id}/events")
    def run_events(run_id: str, after_seq: int = Query(0, ge=0)) -> JSONResponse:
        if run_id not in app_obj.world.snapshot().runs:
            return _error(404, "没有找到这次任务。")
        events = app_obj.store.read(run_id=run_id, since_seq=after_seq)
        # payload 原样给前端，只摘掉审批 token：界面需要看到"批准的是什么"，
        # 但没有任何理由把可重放的凭据发给浏览器。
        body = [
            {
                "seq": event.seq,
                "type": event.type.value,
                "at": event.at,
                "payload": _public_payload(event.payload),
            }
            for event in events
        ]
        next_seq = events[-1].seq if events else after_seq
        return JSONResponse({"events": body, "next_seq": next_seq})

    @api.get("/api/runs/{run_id}/timeline")
    def run_timeline(run_id: str) -> JSONResponse:
        """事件 → 人话时间线 + 星图节点（前端不解析事件）。"""
        if run_id not in app_obj.world.snapshot().runs:
            return _error(404, "没有找到这次任务。")
        events = list(app_obj.store.read(run_id=run_id))
        items = build_timeline(events, run_id)
        return JSONResponse(
            {
                "run_id": run_id,
                "verdict": run_verdict_label(events, run_id),
                "verification": verification_summary(events, run_id),
                "step_statuses": step_statuses(events, run_id),
                "items": items,
                "nodes": timeline_nodes(items),
            }
        )

    @api.get("/api/flow/topology")
    def flow_topology() -> JSONResponse:
        """运行台的静态骨架：部件分组 / 相位 / 不变量（前端缓存一次）。"""

        return JSONResponse(topology())

    @api.get("/api/runs/{run_id}/console")
    def run_console(run_id: str) -> JSONResponse:
        """一次 turn 的运行台视图（环/步骤/事件流/部件活跃度，单快照）。

        读全量事件再按 turn 窗口过滤：受理/计划/交付是 turn 级事件，按
        run 过滤会让前两相永远空（见 `flow.turn_window`）。
        """

        run = app_obj.world.snapshot().runs.get(run_id)
        if run is None:
            return _error(404, "没有找到这次任务。")
        return JSONResponse(console_view(list(app_obj.store.read()), run))

    @api.get("/api/logs")
    def recent_logs(after: int = Query(-1, ge=-1)) -> JSONResponse:
        """进程日志只读出口（运维观测，不是事件）：环形窗口 + 游标增量。

        内容 = uvicorn 生命周期 + 服务日志 + 执行链路（route/plan/step/
        verify/failure/repair/run 终态）+ 模型调用 + 异常堆栈；访问线不在。
        ``after=-1`` 取整个窗口，之后带上一页的 ``next`` 做增量。
        面板默认走 ``/api/logs/stream``（SSE 推流），这里是兼容/测试出口。
        """
        entries, cursor = api.state.log_sink.since(after)
        return JSONResponse(
            {
                "logs": [
                    {
                        "id": entry.id,
                        "at": entry.at,
                        "level": entry.level,
                        "logger": entry.logger,
                        "message": entry.message,
                    }
                    for entry in entries
                ],
                "next": cursor,
            }
        )

    @api.get("/api/logs/stream")
    async def stream_logs(
        after: int = Query(-1, ge=-1),
        max_events: int | None = Query(None, ge=1, le=500),
    ) -> StreamingResponse:
        """SSE 推流：连上先回放存量（``after`` 之后），再实时推送每一行。

        推流逻辑在 ``sse_stream``（模块级，可直接测试）；这里只是 HTTP 薄壳。
        """
        return StreamingResponse(
            sse_stream(api.state.log_sink, after=after, max_events=max_events),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    # 静态页必须在所有 API 路由之后挂载，否则 "/" 会把 /healthz、/chat、
    # /runs/* 一起吃掉。构建产物存在时优先用它；否则退回内置单文件页。
    # SPA 深链（/specs、/plans、/test-runs）也必须返回 index.html，
    # 否则刷新页面会 404。
    register_test_platform_routes(api, app_obj)
    if (UI_DIST / "index.html").is_file():
        ui_root = UI_DIST.resolve()

        @api.get("/{path:path}")
        def ui(path: str) -> FileResponse:
            candidate = (ui_root / path).resolve()
            if path and candidate.is_file() and candidate.is_relative_to(ui_root):
                return FileResponse(candidate)
            return FileResponse(ui_root / "index.html")
    else:

        @api.get("/")
        def index() -> FileResponse:
            return FileResponse(STATIC_FILE, media_type="text/html")

    return api


# --------------------------------------------------------------------------- #
# 内部投影：只把对人有用、且不含敏感字段的部分给前端
# --------------------------------------------------------------------------- #


def _turn_payload(outcome: TurnOutcome, approval: dict[str, Any] | None = None) -> dict[str, Any]:
    body: dict[str, Any] = {"status": outcome.status, "message": _message(outcome)}
    if outcome.error_code:
        body["error_code"] = outcome.error_code

    if outcome.status == "needs_input":
        question = outcome.question
        body["slot"] = question.slot if question is not None else ""
        body["choices"] = [
            {"label": option, "value": option} for option in (question.options if question is not None else ())
        ]

    if outcome.run_id:
        body["run_id"] = outcome.run_id

    # 让用户看见自己正在批什么（红队 RT-H3）：只给行为摘要，不给 token。
    if outcome.status == RunStatus.WAITING_HUMAN and approval:
        body["approval"] = {
            "step_id": approval.get("step_id", ""),
            "what": approval.get("context") or approval.get("step_id", ""),
        }

    if outcome.status == "answered" and outcome.result is not None:
        body["result"] = _result_payload(outcome.result)

    # 交付形状（D-060/D-061）：事实块与解读分字段给前端，不再有 regime/checks。
    if outcome.delivery is not None:
        body["delivery"] = {
            "facts": outcome.delivery.facts,
            "interpretation": outcome.delivery.interpretation,
            "fallback": dict(outcome.delivery.fallback),
        }

    return body


def _message(outcome: TurnOutcome) -> str:
    """气泡正文：**唯一来源是 `TurnOutcome.text`**（它已经是 delivery 文本）。

    `result.summary` 只是模板事实（RunRecord 的一部分），不再抢气泡（I8：事实与措辞分家）。
    只有 text 为空时才回退到模板摘要。
    """

    if outcome.status == "needs_input":
        return outcome.question.text if outcome.question is not None else "还需要你补充一点信息。"
    if outcome.status == RunStatus.WAITING_HUMAN:
        return WAITING_HUMAN_TEXT
    if outcome.status == "answered":
        if outcome.text:
            return outcome.text
        if outcome.result is not None and outcome.result.summary:
            return outcome.result.summary
        return "处理好了。"
    return outcome.text or ""


def _result_payload(result: Result) -> dict[str, Any]:
    return {
        "verdict": result.verdict.value,
        "summary": result.summary,
        "verification": {
            "contract": sum(1 for step in result.steps if step.verification == "contract"),
            "execution_only": sum(1 for step in result.steps if step.verification == "execution_only"),
            "not_applicable": sum(1 for step in result.steps if step.verification == "not_applicable"),
            "verified_steps": result.verified_steps,
            "execution_only_steps": result.execution_only_steps,
        },
        "steps": [
            {
                "id": step.id,
                "status": step.status,
                "verification": step.verification,
                "postcondition": step.postcondition,
            }
            for step in result.steps
        ],
    }


def _verification_payload(run: Any) -> dict[str, int]:
    """运行中的验证等级计数（来自 fold 投影；未执行的步骤记 not_applicable）。"""
    counts = {"contract": 0, "execution_only": 0, "not_applicable": 0}
    for step in run.steps.values():
        label = step.verification or "not_applicable"
        if label in counts:
            counts[label] += 1
    return counts


def _pending_question(app_obj: App, run_id: str) -> dict[str, Any] | None:
    """当前挂起的问题（如果有）。审批闸口本身不是一个「问题」，所以为 None。

    按 run owner 取，不读默认会话——跨会话的 waiting_human run 也要能问到问题。
    """
    question = app_obj.session_for_run(run_id).pending_question
    if question is None:
        return None
    return {
        "text": question.text,
        "options": list(question.options),
        "slot": question.slot,
    }


def _public_payload(payload: dict[str, Any]) -> dict[str, Any]:
    """事件 payload 给前端的投影：递归去掉审批 token，其余原样。"""
    return {
        key: _public_value(value) for key, value in payload.items() if key.lower() not in {"token", "approval_token"}
    }


def _public_value(value: Any) -> Any:
    if isinstance(value, dict):
        return _public_payload(value)
    if isinstance(value, list):
        return [_public_value(item) for item in value]
    return value


def _error(status_code: int, message: str) -> JSONResponse:
    return JSONResponse(status_code=status_code, content={"status": "error", "message": message})
