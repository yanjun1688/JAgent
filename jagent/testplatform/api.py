"""V8 测试平台 · HTTP 路由。

新增产品面：Spec 导入、TestPlan 设计/审核/执行、TestRun 报告。
不改变 V8 现有 /chat、/api/runs、/api/environments 语义。
"""

from __future__ import annotations

import threading
from typing import TYPE_CHECKING, Any

from fastapi import FastAPI
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from .designer import ModelQuotaExceededError, design_plan
from .explore import explore
from .llm_common import LLMJsonError, ModelUnavailableError
from .llm_spec import LLMSpecError, parse_with_llm
from .plans import (
    PlanError,
    approve_plan,
    delete_plan,
    get_plan,
    list_plans,
    normalize_plan,
    save_plan,
    update_plan,
)
from .repair import explain_run, suggest_repair
from .runner import TestPlatformError, get_test_run, list_test_runs, run_plan
from .specs import (
    SpecError,
    delete_spec,
    get_business_rules,
    get_operations,
    get_spec,
    ingest_spec,
    list_specs,
    update_business_rules,
)
from .standard_candidates import candidates as standard_candidates

if TYPE_CHECKING:
    from ..wiring import App

_LOCK = threading.Lock()


class SpecIngestRequest(BaseModel):
    content: str = ""
    name: str = ""
    env_id: str = ""
    format: str | None = None
    business_rules: str = ""


class DesignRequest(BaseModel):
    spec_id: str = ""
    intent: str = ""


class BusinessRulesRequest(BaseModel):
    business_rules: str = ""


class PlanCreateRequest(BaseModel):
    spec_id: str = ""
    plan: dict[str, Any] = {}


class PlanRunRequest(BaseModel):
    approve_writes: bool = False


class ExploreRequest(BaseModel):
    spec_id: str = ""
    intent: str = ""


def _error(status: int, code: str, message: str) -> JSONResponse:
    return JSONResponse(status_code=status, content={"error": {"code": code, "message": message}})


def _wrap(exc: Exception) -> JSONResponse:
    if isinstance(exc, ModelQuotaExceededError):
        return _error(503, exc.code, "模型额度或鉴权已耗尽；真实 LLM 评估已停止，请更换模型/额度后重试。")
    if isinstance(exc, ModelUnavailableError):
        return _error(503, exc.code, "没有可用的模型；真实 LLM 能力已停止。")
    if isinstance(exc, LLMJsonError):
        return _error(502, exc.code, f"模型返回的结构不可用：{exc}")
    if isinstance(exc, (SpecError, PlanError, TestPlatformError)):
        code = getattr(exc, "code", "invalid_request")
        message = str(exc)
        status = 404 if "没有找到" in message else (428 if code == "write_approval_required" else 400)
        return _error(status, code, message)
    raise exc


def register_test_platform_routes(api: FastAPI, app_obj: App) -> None:  # noqa: C901
    root = app_obj.root

    @api.get("/api/specs")
    def specs_list() -> JSONResponse:
        return JSONResponse({"specs": list_specs(root)})

    @api.post("/api/specs")
    def specs_create(payload: SpecIngestRequest) -> JSONResponse:
        if not payload.content.strip():
            return _error(400, "empty_spec", "请提供 API 文档内容。")
        if not payload.env_id.strip():
            return _error(400, "env_required", "请选择被测环境。")
        try:
            with _LOCK:
                meta = ingest_spec(
                    root,
                    content=payload.content,
                    name=payload.name,
                    env_id=payload.env_id,
                    business_rules=payload.business_rules,
                    format=payload.format,
                )
        except SpecError as deterministic:
            if app_obj.shared.model is None:
                return _wrap(deterministic)
            try:
                meta = parse_with_llm(
                    root,
                    content=payload.content,
                    name=payload.name,
                    env_id=payload.env_id,
                    business_rules=payload.business_rules,
                    model=app_obj.shared.model,
                )
            except ModelQuotaExceededError as exc:
                return _wrap(exc)
            except LLMSpecError as llm_error:
                return _error(
                    400,
                    "spec_parse_failed",
                    f"结构化解析失败：{deterministic}；LLM 解析失败：{llm_error}",
                )
        return JSONResponse({"status": "created", "spec": meta})

    @api.get("/api/specs/{spec_id}")
    def specs_get(spec_id: str) -> JSONResponse:
        try:
            return JSONResponse({"spec": get_spec(root, spec_id)})
        except SpecError as exc:
            return _wrap(exc)

    @api.get("/api/specs/{spec_id}/operations")
    def specs_operations(spec_id: str) -> JSONResponse:
        try:
            return JSONResponse({"operations": get_operations(root, spec_id)})
        except SpecError as exc:
            return _wrap(exc)

    @api.get("/api/specs/{spec_id}/business-rules")
    def specs_business_rules(spec_id: str) -> JSONResponse:
        try:
            return JSONResponse({"business_rules": get_business_rules(root, spec_id)})
        except SpecError as exc:
            return _wrap(exc)

    @api.get("/api/specs/{spec_id}/standard-candidates")
    def specs_standard_candidates(spec_id: str) -> JSONResponse:
        """从文档推导候选判定标准：用户只确认，不写断言。"""
        try:
            return JSONResponse({"candidates": standard_candidates(root, spec_id)})
        except SpecError as exc:
            return _wrap(exc)

    @api.put("/api/specs/{spec_id}/business-rules")
    def specs_update_business_rules(spec_id: str, payload: BusinessRulesRequest) -> JSONResponse:
        try:
            with _LOCK:
                meta = update_business_rules(root, spec_id, payload.business_rules)
        except SpecError as exc:
            return _wrap(exc)
        return JSONResponse({"status": "updated", "spec": meta})

    @api.delete("/api/specs/{spec_id}")
    def specs_delete(spec_id: str) -> JSONResponse:
        try:
            with _LOCK:
                delete_spec(root, spec_id)
        except SpecError as exc:
            return _wrap(exc)
        return JSONResponse({"status": "deleted"})

    @api.post("/api/test-plans/design")
    def plans_design(payload: DesignRequest) -> JSONResponse:
        try:
            result = design_plan(
                root,
                spec_id=payload.spec_id,
                intent=payload.intent,
                model=app_obj.shared.model,
            )
        except (SpecError, PlanError, ModelQuotaExceededError) as exc:
            return _wrap(exc)
        return JSONResponse(result)

    @api.get("/api/test-plans")
    def plans_list() -> JSONResponse:
        return JSONResponse({"plans": list_plans(root)})

    @api.post("/api/test-plans")
    def plans_create(payload: PlanCreateRequest) -> JSONResponse:
        try:
            with _LOCK:
                plan = normalize_plan(root, payload.plan, spec_id=payload.spec_id)
                plan = save_plan(root, plan)
        except (SpecError, PlanError) as exc:
            return _wrap(exc)
        return JSONResponse({"status": "created", "plan": plan})

    @api.get("/api/test-plans/{plan_id}")
    def plans_get(plan_id: str) -> JSONResponse:
        try:
            return JSONResponse({"plan": get_plan(root, plan_id)})
        except PlanError as exc:
            return _wrap(exc)

    @api.put("/api/test-plans/{plan_id}")
    def plans_update(plan_id: str, payload: PlanCreateRequest) -> JSONResponse:
        try:
            with _LOCK:
                plan = update_plan(root, plan_id, payload.plan)
        except (SpecError, PlanError) as exc:
            return _wrap(exc)
        return JSONResponse({"status": "updated", "plan": plan})

    @api.post("/api/test-plans/{plan_id}/approve")
    def plans_approve(plan_id: str) -> JSONResponse:
        try:
            with _LOCK:
                plan = approve_plan(root, plan_id)
        except PlanError as exc:
            return _wrap(exc)
        return JSONResponse({"status": "approved", "plan": plan})

    @api.delete("/api/test-plans/{plan_id}")
    def plans_delete(plan_id: str) -> JSONResponse:
        try:
            with _LOCK:
                delete_plan(root, plan_id)
        except PlanError as exc:
            return _wrap(exc)
        return JSONResponse({"status": "deleted"})

    @api.post("/api/test-plans/{plan_id}/run")
    def plans_run(plan_id: str, payload: PlanRunRequest) -> JSONResponse:
        try:
            result = run_plan(root, plan_id, approve_writes=payload.approve_writes)
        except (PlanError, TestPlatformError) as exc:
            return _wrap(exc)
        return JSONResponse({"test_run": result})

    @api.get("/api/test-runs")
    def test_runs_list() -> JSONResponse:
        return JSONResponse({"test_runs": list_test_runs(root)})

    @api.get("/api/test-runs/{test_run_id}")
    def test_runs_get(test_run_id: str) -> JSONResponse:
        try:
            return JSONResponse({"test_run": get_test_run(root, test_run_id)})
        except TestPlatformError as exc:
            return _wrap(exc)

    @api.post("/api/test-runs/{test_run_id}/explain")
    def test_runs_explain(test_run_id: str) -> JSONResponse:
        try:
            result = explain_run(root, test_run_id, app_obj.shared.model)
        except (TestPlatformError, ModelQuotaExceededError, ModelUnavailableError, LLMJsonError) as exc:
            return _wrap(exc)
        return JSONResponse({"explanation": result})

    @api.post("/api/test-runs/{test_run_id}/repair")
    def test_runs_repair(test_run_id: str) -> JSONResponse:
        try:
            result = suggest_repair(root, test_run_id, app_obj.shared.model)
        except (TestPlatformError, ModelQuotaExceededError, ModelUnavailableError, LLMJsonError) as exc:
            return _wrap(exc)
        return JSONResponse({"repair": result})

    @api.post("/api/explore")
    def explore_create(payload: ExploreRequest) -> JSONResponse:
        try:
            result = explore(
                root,
                spec_id=payload.spec_id,
                intent=payload.intent,
                model=app_obj.shared.model,
            )
        except (SpecError, ModelQuotaExceededError, ModelUnavailableError, LLMJsonError) as exc:
            return _wrap(exc)
        return JSONResponse(result)


__all__ = ["register_test_platform_routes"]
