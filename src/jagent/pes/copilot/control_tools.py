"""自然语言控制面工具：服务/环境/凭据/模型配置与 API Studio 的高层编排。

这里只做"把已有后端能力安全地暴露为 Copilot 工具"和一个小型一键编排，
不绕过各 Store / Runner 自身的校验与审批状态机。
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import asdict
from typing import Any

from fastapi import HTTPException

from ..api_studio import fetch_spec_from_url, generate_flow_cases, generate_test_cases, parse_openapi_spec
from ..api_studio_runner import build_execution_plan, render_verification_report
from .spec import ToolSpec, coerce_bool, coerce_mapping, require_str

_SERVICE_STRING_FIELDS = (
    "name",
    "workspace_path",
    "compose_file",
    "base_url",
    "health_url",
    "openapi_url",
    "api_project_id",
    "runtime_mode",
)
_SERVICE_INT_FIELDS = ("sla_latency_ms", "port")


def _service_create_kwargs(args: Mapping[str, Any]) -> dict[str, Any]:
    name = require_str(args, "name")
    workspace_path = require_str(args, "workspace_path")
    kwargs: dict[str, Any] = {"name": name, "workspace_path": workspace_path}
    for key in ("compose_file", "base_url", "health_url", "openapi_url", "api_project_id", "runtime_mode"):
        if key in args and args[key] is not None:
            kwargs[key] = str(args[key]).strip()
    for key in _SERVICE_INT_FIELDS:
        if key in args and args[key] not in (None, ""):
            try:
                kwargs[key] = int(args[key])
            except (TypeError, ValueError) as exc:
                raise ValueError(f"{key} 必须是整数") from exc
    return kwargs


def _service_update_patch(args: Mapping[str, Any]) -> dict[str, Any]:
    patch: dict[str, Any] = {}
    for key in _SERVICE_STRING_FIELDS:
        if key in args and args[key] is not None:
            text = str(args[key]).strip()
            if key in ("name", "workspace_path") and not text:
                raise ValueError(f"{key} 不能为空")
            patch[key] = text
    for key in _SERVICE_INT_FIELDS:
        if key in args and args[key] not in (None, ""):
            try:
                patch[key] = int(args[key])
            except (TypeError, ValueError) as exc:
                raise ValueError(f"{key} 必须是整数") from exc
    if not patch:
        raise ValueError("至少提供一个要修改的服务字段")
    return patch


def _register_ops_control_tools(reg: Any, app: Any) -> None:  # noqa: C901
    def _register_service(args: Mapping[str, Any]) -> dict[str, Any]:
        return {"service": app.ops_store.create_service(**_service_create_kwargs(args)).to_dict()}

    def _update_service(args: Mapping[str, Any]) -> dict[str, Any]:
        sid = require_str(args, "service_id")
        try:
            return {"service": app.ops_store.update_service(sid, _service_update_patch(args)).to_dict()}
        except KeyError as exc:
            raise ValueError(f"service not found: {sid}") from exc

    def _delete_service(args: Mapping[str, Any]) -> dict[str, Any]:
        sid = require_str(args, "service_id")
        if not app.ops_store.delete_service(sid):
            raise ValueError(f"service not found: {sid}")
        return {"deleted": True, "service_id": sid}

    def _start_service(args: Mapping[str, Any]) -> dict[str, Any]:
        sid = require_str(args, "service_id")
        if app.ops_store.get_service(sid) is None:
            raise ValueError(f"service not found: {sid}")
        params = {"build": coerce_bool(args.get("build"), True)}
        return dict(app.runbook_engine.trigger(sid, "deploy_compose", params).to_dict())

    def _get_execution(args: Mapping[str, Any]) -> dict[str, Any]:
        exec_id = require_str(args, "exec_id")
        ex = app.ops_store.get_execution(exec_id)
        if ex is None:
            raise ValueError(f"execution not found: {exec_id}")
        return dict(ex.to_dict())

    def _list_signals(args: Mapping[str, Any]) -> dict[str, Any]:
        limit_raw = args.get("limit", 50)
        try:
            limit = max(1, min(500, int(limit_raw or 50)))
        except (TypeError, ValueError) as exc:
            raise ValueError("limit 必须是整数") from exc
        rows = app.ops_store.list_signals(service_id=str(args.get("service_id") or ""), limit=limit)
        return {"signals": [row.to_dict() for row in rows]}

    def _get_incident(args: Mapping[str, Any]) -> dict[str, Any]:
        incident_id = require_str(args, "incident_id")
        inc = app.ops_store.get_incident(incident_id)
        if inc is None:
            raise ValueError(f"incident not found: {incident_id}")
        return dict(inc.to_dict())

    def _delete_incident(args: Mapping[str, Any]) -> dict[str, Any]:
        incident_id = require_str(args, "incident_id")
        if not app.ops_store.delete_incident(incident_id):
            raise ValueError(f"incident not found: {incident_id}")
        return {"deleted": True, "incident_id": incident_id}

    specs = [
        ToolSpec(
            name="ops_register_service",
            category="ops",
            description=(
                "注册新的被运维/被测服务。用户说启动某服务但 ops_list_services 找不到时，先确认/询问工作区路径，"
                "再用本工具登记。runtime_mode 支持 docker 或 local_process；工作区必须真实存在且契约文件有效。"
            ),
            parameters={
                "name": "服务名称（必填）",
                "workspace_path": "服务代码/Compose 所在绝对或相对路径（必填）",
                "compose_file": "compose 文件，默认 docker-compose.yml",
                "base_url": "可选，服务基地址",
                "health_url": "可选，健康检查 URL",
                "openapi_url": "可选，OpenAPI 地址",
                "api_project_id": "可选，关联 API Studio 项目 ID",
                "runtime_mode": "docker 或 local_process，默认 docker",
                "sla_latency_ms": "可选，SLA 毫秒数，默认 1000",
                "port": "可选，local_process 端口，默认 8100",
            },
            parameter_types={"sla_latency_ms": "integer", "port": "integer"},
            is_write=True,
            handler=lambda a: _register_service(a),
        ),
        ToolSpec(
            name="ops_update_service",
            category="ops",
            description="修改已注册服务的名称、工作区、地址、健康检查 URL、runtime_mode 等配置。",
            parameters={
                "service_id": "服务 ID（必填）",
                "name": "可选新名称",
                "workspace_path": "可选新工作区",
                "compose_file": "可选新 compose 文件",
                "base_url": "可选新基地址",
                "health_url": "可选新健康地址",
                "openapi_url": "可选新 OpenAPI 地址",
                "api_project_id": "可选新关联项目",
                "runtime_mode": "可选 docker/local_process",
                "sla_latency_ms": "可选",
                "port": "可选",
            },
            parameter_types={"sla_latency_ms": "integer", "port": "integer"},
            is_write=True,
            handler=lambda a: _update_service(a),
        ),
        ToolSpec(
            name="ops_delete_service",
            category="ops",
            description="删除已注册的服务记录（只删登记，不停止远端进程）。",
            parameters={"service_id": "服务 ID（必填）"},
            is_write=True,
            handler=lambda a: _delete_service(a),
        ),
        ToolSpec(
            name="ops_start_service",
            category="ops",
            description=(
                "启动/部署已注册服务：触发 deploy_compose（Docker Compose 会构建启动；local_process 会启动本地进程）。"
                "这是写操作，返回 awaiting_approval 时必须把 exec_id 告诉用户并等待用户明确批准。"
            ),
            parameters={"service_id": "服务 ID（必填）", "build": "可选 bool，是否构建，默认 true"},
            parameter_types={"build": "boolean"},
            is_write=True,
            handler=lambda a: _start_service(a),
        ),
        ToolSpec(
            name="ops_get_execution",
            category="ops",
            description="查看单个 Runbook 执行的当前状态、输出与错误。",
            parameters={"exec_id": "执行 ID（必填）"},
            is_write=False,
            handler=lambda a: _get_execution(a),
        ),
        ToolSpec(
            name="ops_list_signals",
            category="ops",
            description="查看服务信号/事件流，可按 service_id 过滤。",
            parameters={"service_id": "可选服务 ID", "limit": "可选条数，默认 50"},
            parameter_types={"limit": "integer"},
            is_write=False,
            handler=lambda a: _list_signals(a),
        ),
        ToolSpec(
            name="ops_get_incident",
            category="ops",
            description="查看单个运维故障单详情。",
            parameters={"incident_id": "故障单 ID（必填）"},
            is_write=False,
            handler=lambda a: _get_incident(a),
        ),
        ToolSpec(
            name="ops_delete_incident",
            category="ops",
            description="删除运维故障单。",
            parameters={"incident_id": "故障单 ID（必填）"},
            is_write=True,
            handler=lambda a: _delete_incident(a),
        ),
    ]
    for spec in specs:
        reg.register(spec)


def _studio_project_or_raise(app: Any, project_id: str) -> dict[str, Any]:
    proj = app.api_projects.get_project(project_id)
    if proj is None:
        raise ValueError(f"project not found: {project_id}")
    return dict(proj)


def _studio_update_project(app: Any, args: Mapping[str, Any]) -> dict[str, Any]:
    pid = require_str(args, "project_id")
    patch: dict[str, Any] = {}
    for key in ("name", "base_url", "credential_id", "service_id"):
        if key in args and args[key] is not None:
            value = str(args[key]).strip()
            if key == "name" and not value:
                raise ValueError("name 不能为空")
            if key == "base_url":
                value = value.rstrip("/")
            patch[key] = value
    if not patch:
        raise ValueError("至少提供一个要修改的项目字段")
    try:
        return {"project": app.api_projects.update_project(pid, patch)}
    except KeyError as exc:
        raise ValueError(f"project not found: {pid}") from exc


def _studio_save_cases(app: Any, args: Mapping[str, Any]) -> dict[str, Any]:
    pid = require_str(args, "project_id")
    _studio_project_or_raise(app, pid)
    raw = args.get("cases")
    if isinstance(raw, str):
        import json

        try:
            raw = json.loads(raw)
        except ValueError as exc:
            raise ValueError("cases 必须是 JSON 数组") from exc
    if not isinstance(raw, list) or not all(isinstance(case, Mapping) for case in raw):
        raise ValueError("cases 必须是对象数组")
    saved = app.api_projects.save_cases(pid, raw)
    return {"count": len(saved), "cases": saved}


def _studio_plan_run(app: Any, args: Mapping[str, Any]) -> dict[str, Any]:
    pid = require_str(args, "project_id")
    proj = _studio_project_or_raise(app, pid)
    raw_cases = args.get("cases")
    cases = raw_cases if isinstance(raw_cases, list) else app.api_projects.get_cases(pid)
    steps = build_execution_plan(
        cases,
        base_url=str(args.get("base_url") or proj.get("base_url") or "").strip(),
        credential_id=str(args.get("credential_id") or proj.get("credential_id") or ""),
        require_write_approval=coerce_bool(args.get("require_write_approval"), True),
    )
    return {"project_id": pid, "steps_count": len(steps), "steps": steps}


def _studio_onboard_and_run(app: Any, args: Mapping[str, Any]) -> dict[str, Any]:
    spec_url = str(args.get("spec_url") or args.get("url") or "").strip()
    spec_content = str(args.get("spec_content") or args.get("content") or "").strip()
    if not spec_url and not spec_content:
        raise ValueError("需要 spec_url 或 spec_content（OpenAPI JSON/YAML）")
    raw = fetch_spec_from_url(spec_url) if spec_url else spec_content
    parsed = parse_openapi_spec(raw)
    operations = list(parsed.get("operations") or [])
    if not operations:
        raise ValueError("OpenAPI 契约中没有解析到可测试的 operation")
    base_url = str(args.get("base_url") or "").strip().rstrip("/")
    servers = parsed.get("servers") or []
    if not base_url and servers:
        base_url = str(servers[0]).rstrip("/")
    if not base_url:
        raise ValueError("缺少 base_url，且契约没有 servers；请补充目标服务地址")
    name = str(args.get("name") or parsed.get("title") or "API 测试项目").strip() or "API 测试项目"
    credential_id = str(args.get("credential_id") or "").strip()
    project = app.api_projects.create_project(name=name, base_url=base_url, credential_id=credential_id)
    pid = str(project["id"])
    try:
        project = dict(app.api_projects.update_project(pid, {**parsed}))
        cases = generate_test_cases(
            project,
            custom_instructions=str(args.get("custom_instructions") or ""),
            model=app.model,
            assembler=getattr(app, "context_assembler", None),
        )
        flow_count = 0
        if coerce_bool(args.get("generate_flow"), False):
            flow_cases = generate_flow_cases(
                project,
                goal=str(args.get("goal") or ""),
                model=app.model,
                assembler=getattr(app, "context_assembler", None),
            )
            flow_count = len(flow_cases)
            cases.extend(flow_cases)
        if not cases:
            raise ValueError("没有生成出可执行用例")
        app.api_projects.save_cases(pid, cases)
        result: dict[str, Any] = {
            "project": {"id": pid, "name": project.get("name"), "base_url": base_url},
            "operations_count": len(operations),
            "cases_count": len(cases),
            "flow_cases_count": flow_count,
            "run_requested": coerce_bool(args.get("run"), True),
            "status": "project_ready",
        }
        if result["run_requested"]:
            run_doc = app.api_studio_runner.start_run(
                pid,
                base_url=base_url,
                cases=cases,
                credential_id=credential_id,
                require_write_approval=coerce_bool(args.get("require_write_approval"), True),
            )
            result["run"] = {
                "run_id": run_doc.get("run_id"),
                "status": run_doc.get("status"),
                "pending_approval": run_doc.get("pending_approval"),
                "passed": sum(1 for step in run_doc.get("steps") or [] if step.get("status") == "passed"),
                "failed": sum(1 for step in run_doc.get("steps") or [] if step.get("status") == "failed"),
                "total_steps": len(run_doc.get("steps") or []),
            }
            result["run_id"] = run_doc.get("run_id")
            result["status"] = run_doc.get("status")
            result["pending_approval"] = run_doc.get("pending_approval")
        return result
    except Exception:
        # Onboarding is intentionally atomic: if anything before a run starts
        # fails, remove the half-created project so retry does not mint duplicates.
        # A failed RUN is different: the run document is useful audit evidence,
        # so it is never rolled back here.
        try:
            runs = app.api_projects.list_runs(pid)
        except Exception:
            runs = []
        if not runs:
            app.api_projects.delete_project(pid)
        raise


def _verify_run_outcome(_args: Mapping[str, Any], data: Any) -> tuple[bool, str]:
    if not isinstance(data, Mapping):
        return False, "返回格式非映射"
    status = str(data.get("status") or "").lower()
    if status in ("failed", "rejected", "cancelled", "error"):
        return False, f"执行未成功 (status={status})"
    return True, f"状态核验通过 (status={status or 'ok'})"


def _register_studio_control_tools(reg: Any, app: Any) -> None:  # noqa: C901
    def _get_project(args: Mapping[str, Any]) -> dict[str, Any]:
        return _studio_project_or_raise(app, require_str(args, "project_id"))

    def _delete_project(args: Mapping[str, Any]) -> dict[str, Any]:
        pid = require_str(args, "project_id")
        if not app.api_projects.delete_project(pid):
            raise ValueError(f"project not found: {pid}")
        return {"deleted": True, "project_id": pid}

    def _get_cases(args: Mapping[str, Any]) -> dict[str, Any]:
        pid = require_str(args, "project_id")
        _studio_project_or_raise(app, pid)
        return {"project_id": pid, "cases": app.api_projects.get_cases(pid)}

    def _list_runs(args: Mapping[str, Any]) -> dict[str, Any]:
        pid = require_str(args, "project_id")
        _studio_project_or_raise(app, pid)
        return {"project_id": pid, "runs": app.api_projects.list_runs(pid)}

    def _get_run(args: Mapping[str, Any]) -> dict[str, Any]:
        run_id = require_str(args, "run_id")
        run = app.api_projects.get_run(run_id)
        if run is None:
            raise ValueError(f"run not found: {run_id}")
        return dict(run)

    def _fork_run(args: Mapping[str, Any]) -> dict[str, Any]:
        run_id = require_str(args, "run_id")
        raw_index = args.get("from_step_index")
        if raw_index is None or raw_index == "":
            raise ValueError("from_step_index 必须是非负整数")
        try:
            index = int(raw_index)
        except (TypeError, ValueError) as exc:
            raise ValueError("from_step_index 必须是非负整数") from exc
        if index < 0:
            raise ValueError("from_step_index 必须是非负整数")
        try:
            return dict(
                app.api_studio_runner.fork_run(
                    run_id,
                    from_step_index=index,
                    overrides=coerce_mapping(args.get("overrides"), "overrides"),
                )
            )
        except KeyError as exc:
            raise ValueError(f"run not found: {run_id}") from exc

    def _get_report(args: Mapping[str, Any]) -> dict[str, Any]:
        run_id = require_str(args, "run_id")
        run = app.api_projects.get_run(run_id)
        if run is None:
            raise ValueError(f"run not found: {run_id}")
        proj = app.api_projects.get_project(str(run.get("project_id") or "")) or {"name": "API Studio"}
        return {"run_id": run_id, "report": render_verification_report(proj, run)}

    specs = [
        ToolSpec(
            name="studio_onboard_and_run",
            category="api_studio",
            description=(
                "一句话完成 API 项目接入：拉取/解析 OpenAPI → 创建项目 → 生成并保存测试用例 → 默认立即启动测试。"
                "spec_url 支持 OpenAPI URL；或给 spec_content。base_url 可省略（取契约 servers），"
                "generate_flow=true 时追加端到端链路用例。需要鉴权时必须传 credential_id"
                "（先用 credentials_save 建凭据）。start_run 的写用例默认 waiting approval，"
                "返回 awaiting_approval/run_id 时告知用户回复『批准』或『拒绝』。"
            ),
            parameters={
                "spec_url": "OpenAPI JSON/YAML 的 URL（与 spec_content 二选一）",
                "spec_content": "OpenAPI JSON/YAML 文本（与 spec_url 二选一）",
                "name": "可选项目名，默认取 OpenAPI title",
                "base_url": "可选目标服务基地址，默认取 servers[0]",
                "credential_id": "可选鉴权凭据 ID",
                "custom_instructions": "可选测试用例生成约束",
                "generate_flow": "可选 bool，是否同时生成端到端业务链路用例",
                "goal": "可选链路目标",
                "run": "可选 bool，默认 true；false 只接入并生成用例不跑",
                "require_write_approval": "可选 bool，默认 true（写请求需人工审批）",
            },
            parameter_types={"generate_flow": "boolean", "run": "boolean", "require_write_approval": "boolean"},
            is_write=True,
            handler=lambda a: _studio_onboard_and_run(app, a),
            post_verify=_verify_run_outcome,
        ),
        ToolSpec(
            name="studio_get_project",
            category="api_studio",
            description="查看单个 API Studio 项目（含 operations/cases 元数据/合规结果）。",
            parameters={"project_id": "项目 ID（必填）"},
            is_write=False,
            handler=lambda a: _get_project(a),
        ),
        ToolSpec(
            name="studio_update_project",
            category="api_studio",
            description="修改项目名称、base_url、绑定/service_id 或 credential_id。",
            parameters={
                "project_id": "项目 ID（必填）",
                "name": "可选新项目名",
                "base_url": "可选新基地址",
                "credential_id": "可选鉴权凭据 ID（空串可解绑）",
                "service_id": "可选关联 Ops 服务 ID（空串可解绑）",
            },
            is_write=True,
            handler=lambda a: _studio_update_project(app, a),
        ),
        ToolSpec(
            name="studio_delete_project",
            category="api_studio",
            description="删除 API Studio 项目及其用例与运行记录。",
            parameters={"project_id": "项目 ID（必填）"},
            is_write=True,
            handler=lambda a: _delete_project(a),
        ),
        ToolSpec(
            name="studio_get_cases",
            category="api_studio",
            description="读取项目的测试用例列表。",
            parameters={"project_id": "项目 ID（必填）"},
            is_write=False,
            handler=lambda a: _get_cases(a),
        ),
        ToolSpec(
            name="studio_save_cases",
            category="api_studio",
            description="整体保存项目的测试用例数组。",
            parameters={"project_id": "项目 ID（必填）", "cases": "用例对象数组（必填）"},
            parameter_types={"cases": "array"},
            is_write=True,
            handler=lambda a: _studio_save_cases(app, a),
        ),
        ToolSpec(
            name="studio_plan_run",
            category="api_studio",
            description="只预览执行计划，不实际发请求。",
            parameters={
                "project_id": "项目 ID（必填）",
                "base_url": "可选覆盖 base_url",
                "credential_id": "可选覆盖凭据",
                "require_write_approval": "可选 bool，默认 true",
                "cases": "可选覆盖用例数组",
            },
            parameter_types={"require_write_approval": "boolean", "cases": "array"},
            is_write=False,
            handler=lambda a: _studio_plan_run(app, a),
        ),
        ToolSpec(
            name="studio_list_runs",
            category="api_studio",
            description="列出项目的 API 测试运行记录。",
            parameters={"project_id": "项目 ID（必填）"},
            is_write=False,
            handler=lambda a: _list_runs(a),
        ),
        ToolSpec(
            name="studio_get_run",
            category="api_studio",
            description="查看单次 API 测试运行的详细步骤、状态与审批信息。",
            parameters={"run_id": "运行 ID（必填）"},
            is_write=False,
            handler=lambda a: _get_run(a),
        ),
        ToolSpec(
            name="studio_fork_run",
            category="api_studio",
            description="从某个失败步骤 fork 一次新的 API 测试运行（可带 overrides）。",
            parameters={
                "run_id": "运行 ID（必填）",
                "from_step_index": "从第几步开始（0 基整数，必填）",
                "overrides": "可选变量覆盖对象",
            },
            parameter_types={"from_step_index": "integer", "overrides": "object"},
            is_write=True,
            handler=lambda a: _fork_run(a),
        ),
        ToolSpec(
            name="studio_get_report",
            category="api_studio",
            description="生成指定 API 测试运行的 Markdown 验证报告。",
            parameters={"run_id": "运行 ID（必填）"},
            is_write=False,
            handler=lambda a: _get_report(a),
        ),
    ]
    for spec in specs:
        reg.register(spec)


def _call_mcp_helper(app: Any, helper_name: str, env_id: str) -> dict[str, Any]:
    from .. import routes_domain

    helper = getattr(routes_domain, helper_name)
    try:
        return dict(helper(app, env_id))
    except HTTPException as exc:
        raise ValueError(str(exc.detail)) from exc


def _mcp_env_or_raise(app: Any, env_id: str) -> Any:
    entry = app.environments.get(env_id)
    if entry is None:
        raise ValueError(f"unknown environment: {env_id}")
    return entry


def _save_environment(app: Any, args: Mapping[str, Any]) -> dict[str, Any]:
    supplied_id = str(args.get("env_id") or "").strip()
    env_id = supplied_id or str(args.get("name") or "").strip()
    if not env_id:
        raise ValueError("env_id 或 name 必填")
    existing = app.environments.get(env_id)
    if "api_key" in args:
        raise ValueError("不得在对话工具里传 api_key；请用 credentials_save 建凭据后绑定 credential_id")
    base_url = str(args.get("base_url") or (existing.url if existing is not None else "")).strip()
    if not base_url:
        raise ValueError("base_url 必填")
    if not base_url.startswith(("http://", "https://")):
        raise ValueError("base_url 必须以 http:// 或 https:// 开头")
    headers_present = "headers" in args and args["headers"] is not None
    headers = coerce_mapping(args.get("headers"), "headers") if headers_present else None
    auth_type = str(args["auth_type"]).strip() if "auth_type" in args and args.get("auth_type") is not None else None
    credential_id = (
        str(args["credential_id"]).strip()
        if "credential_id" in args and args.get("credential_id") is not None
        else None
    )
    note = str(args["note"]) if "note" in args and args.get("note") is not None else None
    start_command = (
        str(args["start_command"]).strip()
        if "start_command" in args and args.get("start_command") is not None
        else None
    )
    enabled = coerce_bool(args["enabled"]) if "enabled" in args and args.get("enabled") is not None else None
    app.environments.upsert(
        env_id=env_id,
        name=str(args.get("name") or (existing.name if existing is not None else env_id)),
        url=base_url,
        note=note,
        enabled=enabled,
        auth_type=auth_type,
        headers=headers,
        credential_id=credential_id,
        start_command=start_command,
    )
    app.reload()
    row = app.environments.row_of(env_id)
    if row is None:
        raise RuntimeError("environment upsert failed")
    return {"environment": row}


def _register_mcp_control_tools(reg: Any, app: Any) -> None:  # noqa: C901
    def _list(args: Mapping[str, Any]) -> dict[str, Any]:
        rows = app.environments.rows()
        engine = getattr(app, "copilot_engine", None)
        health = engine.registry.mcp_health_snapshot() if engine is not None else {}
        for row in rows:
            info = health.get(str(row.get("env_id") or ""))
            if info:
                row["bridge_status"] = info.get("status")
                row["tools_count"] = info.get("tools_count")
                row["status_detail"] = info.get("detail")
        return {"environments": rows, "active": app.environments.active()}

    def _delete(args: Mapping[str, Any]) -> dict[str, Any]:
        env_id = require_str(args, "env_id")
        if not app.environments.delete(env_id):
            raise ValueError(f"unknown environment: {env_id}")
        app.reload()
        return {"deleted": True, "env_id": env_id}

    def _set_enabled(args: Mapping[str, Any]) -> dict[str, Any]:
        env_id = require_str(args, "env_id")
        enabled = coerce_bool(args.get("enabled"), True)
        if not app.environments.set_enabled(env_id, enabled):
            raise ValueError(f"unknown environment: {env_id}")
        app.reload()
        return {"status": "ok", "env_id": env_id, "enabled": enabled}

    def _disable_all(args: Mapping[str, Any]) -> dict[str, Any]:
        app.environments.disable_all()
        app.reload()
        return {"status": "ok", "enabled": False}

    def _ping(args: Mapping[str, Any]) -> dict[str, Any]:
        env_id = require_str(args, "env_id")
        _mcp_env_or_raise(app, env_id)
        return _call_mcp_helper(app, "_ping_mcp_server", env_id)

    def _start(args: Mapping[str, Any]) -> dict[str, Any]:
        env_id = require_str(args, "env_id")
        _mcp_env_or_raise(app, env_id)
        return _call_mcp_helper(app, "_start_mcp_server", env_id)

    def _probe_all(args: Mapping[str, Any]) -> dict[str, Any]:
        from .. import routes_domain

        try:
            return dict(routes_domain._probe_all_mcp_servers(app))
        except HTTPException as exc:
            raise ValueError(str(exc.detail)) from exc

    specs = [
        ToolSpec(
            name="mcp_list_environments",
            category="environment",
            description="列出 MCP 环境/扩展服务，含启停状态、本地 URL 判定、健康快照。",
            parameters={},
            is_write=False,
            handler=lambda a: _list(a),
        ),
        ToolSpec(
            name="mcp_save_environment",
            category="environment",
            description=(
                "新增或修改一个 MCP 环境（URL、启停、说明、start_command、headers、credential_id、auth_type）。"
                "鉴权请先用 credentials_save 建凭据再传 credential_id；本工具不接受明文 api_key。"
            ),
            parameters={
                "env_id": "环境 ID（新增必填；修改也用它定位）",
                "name": "可选显示名，新环境默认同 env_id",
                "base_url": "MCP 服务 URL（新增必填）",
                "auth_type": "可选鉴权类型：bearer/api_key/none 等",
                "credential_id": "可选凭据 ID",
                "note": "可选备注",
                "start_command": "可选本地一键启动命令",
                "headers": "可选自定义 header 对象",
                "enabled": "可选 bool，是否启用",
            },
            parameter_types={"headers": "object", "enabled": "boolean"},
            is_write=True,
            handler=lambda a: _save_environment(app, a),
        ),
        ToolSpec(
            name="mcp_delete_environment",
            category="environment",
            description="删除一个 MCP 环境。",
            parameters={"env_id": "环境 ID（必填）"},
            is_write=True,
            handler=lambda a: _delete(a),
        ),
        ToolSpec(
            name="mcp_set_environment_enabled",
            category="environment",
            description="启用或停用指定 MCP 环境（热刷新动态工具）。",
            parameters={"env_id": "环境 ID（必填）", "enabled": "true 启用，false 停用"},
            parameter_types={"enabled": "boolean"},
            is_write=True,
            handler=lambda a: _set_enabled(a),
        ),
        ToolSpec(
            name="mcp_disable_all_environments",
            category="environment",
            description="停用全部 MCP 环境。",
            parameters={},
            is_write=True,
            handler=lambda a: _disable_all(a),
        ),
        ToolSpec(
            name="mcp_ping_environment",
            category="environment",
            description="探测单个 MCP 服务连通性并返回工具数量与延迟。",
            parameters={"env_id": "环境 ID（必填）"},
            is_write=False,
            handler=lambda a: _ping(a),
        ),
        ToolSpec(
            name="mcp_start_environment",
            category="environment",
            description="一键启动本机 MCP 服务（要求是 localhost 且配置了 start_command），并等待其可用。",
            parameters={"env_id": "环境 ID（必填）"},
            is_write=True,
            handler=lambda a: _start(a),
        ),
        ToolSpec(
            name="mcp_probe_all_environments",
            category="environment",
            description="批量探测/拉起所有已配置本地启动命令的 MCP 环境并返回健康快照。",
            parameters={},
            is_write=True,
            handler=lambda a: _probe_all(a),
        ),
    ]
    for spec in specs:
        reg.register(spec)


def _credential_row(app: Any, cred_id: str) -> dict[str, Any]:
    row = app.credentials.row_of(cred_id, usage_map=app.environments.credential_usage())
    if row is None:
        raise ValueError(f"unknown credential: {cred_id}")
    return dict(row)


def _save_credential(app: Any, args: Mapping[str, Any]) -> dict[str, Any]:
    key = str(args.get("cred_id") or args.get("credential_id") or args.get("name") or "").strip()
    if not key:
        raise ValueError("cred_id 或 name 必填")
    scheme = str(args.get("scheme") or "bearer").strip()
    secret = args.get("secret")
    env_ref = args.get("env_ref")
    app.credentials.upsert(
        cred_id=key,
        name=str(args.get("name") or key),
        scheme=scheme,
        secret=None if secret is None else str(secret),
        env_ref=None if env_ref is None else str(env_ref),
        header_name=None if args.get("header_name") is None else str(args.get("header_name")),
        param_name=None if args.get("param_name") is None else str(args.get("param_name")),
        username=None if args.get("username") is None else str(args.get("username")),
        note=None if args.get("note") is None else str(args.get("note")),
    )
    app.reload()
    return {"credential": _credential_row(app, key)}


def _delete_credential(app: Any, args: Mapping[str, Any]) -> dict[str, Any]:
    cred_id = require_str(args, "cred_id")
    used_by = app.environments.credential_usage().get(cred_id, [])
    if used_by:
        raise ValueError(f"凭据正被 MCP 服务引用：{', '.join(used_by)}")
    if not app.credentials.delete(cred_id):
        raise ValueError(f"unknown credential: {cred_id}")
    return {"deleted": True, "cred_id": cred_id}


def _register_credential_control_tools(reg: Any, app: Any) -> None:
    specs = [
        ToolSpec(
            name="credentials_list",
            category="credential",
            description="列出共享凭据（密钥永远掩码，不返回明文）。",
            parameters={},
            is_write=False,
            handler=lambda _a: {"credentials": app.credentials.rows(usage_map=app.environments.credential_usage())},
        ),
        ToolSpec(
            name="credentials_save",
            category="credential",
            description=(
                "新增或修改共享鉴权凭据。scheme 支持 bearer/api_key/header/query/basic 等后端支持值；"
                "可传 secret 或 env_ref（环境变量名）。密钥不会回显，但对话原文会记录，请优先用 env_ref。"
            ),
            parameters={
                "cred_id": "凭据 ID（与 credential_id 二选一；不填可用 name）",
                "name": "显示名",
                "scheme": "鉴权方案，默认 bearer",
                "secret": "可选密钥明文（日志会做脱敏）",
                "env_ref": "可选环境变量名，从环境读取密钥",
                "header_name": "可选，header/key 名称",
                "param_name": "可选，query 参数名",
                "username": "可选 basic 用户名",
                "note": "可选备注",
            },
            is_write=True,
            handler=lambda a: _save_credential(app, a),
        ),
        ToolSpec(
            name="credentials_delete",
            category="credential",
            description="删除未被引用的共享凭据。",
            parameters={"cred_id": "凭据 ID（必填）"},
            is_write=True,
            handler=lambda a: _delete_credential(app, a),
        ),
    ]
    for spec in specs:
        reg.register(spec)


def _save_llm_provider(app: Any, args: Mapping[str, Any]) -> dict[str, Any]:  # noqa: C901
    store = app.llm_providers
    if store is None:
        raise RuntimeError("LLM provider store unavailable")
    pid = str(args.get("provider_id") or args.get("id") or "").strip()
    existing = store.get(pid) if pid else None
    data: dict[str, Any] = asdict(existing) if existing is not None else {}
    if pid:
        data["id"] = pid
    for key in ("name", "provider_type", "base_url", "model", "api_key"):
        if key in args and args[key] is not None:
            value = str(args[key]).strip()
            if key == "api_key" and not value and existing is not None:
                continue
            if key == "base_url":
                value = value.rstrip("/")
            data[key] = value
    for key in ("max_tokens", "timeout_s"):
        if key in args and args[key] not in (None, ""):
            try:
                data[key] = int(args[key]) if key == "max_tokens" else float(args[key])
            except (TypeError, ValueError) as exc:
                raise ValueError(f"{key} 必须是整数/数字") from exc
    for key in ("tiered_thinking", "is_default"):
        if key in args and args[key] is not None:
            data[key] = coerce_bool(args[key])
    entry = store.upsert(data)
    if entry.is_default:
        app.apply_default_llm()
    return dict(entry.to_public_dict())


def _register_llm_control_tools(reg: Any, app: Any) -> None:
    def _set_default(args: Mapping[str, Any]) -> dict[str, Any]:
        pid = require_str(args, "provider_id")
        try:
            entry = app.llm_providers.set_default(pid)
        except KeyError as exc:
            raise ValueError(f"provider not found: {pid}") from exc
        app.apply_default_llm()
        return {"provider": entry.to_public_dict(), "active_model": app.model_name}

    def _test(args: Mapping[str, Any]) -> dict[str, Any]:
        pid = require_str(args, "provider_id")
        try:
            return dict(app.llm_providers.test_provider(pid))
        except KeyError as exc:
            raise ValueError(f"provider not found: {pid}") from exc

    def _delete(args: Mapping[str, Any]) -> dict[str, Any]:
        pid = require_str(args, "provider_id")
        if not app.llm_providers.delete(pid):
            raise ValueError(f"provider not found: {pid}")
        app.apply_default_llm()
        return {"deleted": True, "provider_id": pid, "active_model": app.model_name}

    specs = [
        ToolSpec(
            name="llm_provider_save",
            category="llm",
            description=(
                "新增或修改 BYO-LLM 提供方（OpenAI 兼容）。传 provider_id 时只改给出的字段，api_key 留空则保留旧值；"
                "is_default=true 会立即切换默认模型（从下一轮对话生效）。api_key 在对话记录中会脱敏。"
            ),
            parameters={
                "provider_id": "可选，修改已有提供方时必填；新增可省略",
                "name": "显示名",
                "provider_type": "openai/anthropic/gemini/deepseek/ollama/custom",
                "base_url": "API base URL",
                "api_key": "可选密钥（日志脱敏）",
                "model": "模型名",
                "max_tokens": "可选最大输出 token，默认 4096",
                "timeout_s": "可选超时秒",
                "tiered_thinking": "可选 bool",
                "is_default": "可选 bool，是否设默认",
            },
            parameter_types={
                "max_tokens": "integer",
                "timeout_s": "number",
                "tiered_thinking": "boolean",
                "is_default": "boolean",
            },
            is_write=True,
            handler=lambda a: _save_llm_provider(app, a),
        ),
        ToolSpec(
            name="llm_provider_set_default",
            category="llm",
            description="把指定 BYO-LLM 提供方设为默认（下一轮生效）。",
            parameters={"provider_id": "提供方 ID（必填）"},
            is_write=True,
            handler=lambda a: _set_default(a),
        ),
        ToolSpec(
            name="llm_provider_test",
            category="llm",
            description="探测 BYO-LLM 提供方是否可用，返回延迟与错误。",
            parameters={"provider_id": "提供方 ID（必填）"},
            is_write=False,
            handler=lambda a: _test(a),
        ),
        ToolSpec(
            name="llm_provider_delete",
            category="llm",
            description="删除 BYO-LLM 提供方，并重新选择默认模型。",
            parameters={"provider_id": "提供方 ID（必填）"},
            is_write=True,
            handler=lambda a: _delete(a),
        ),
    ]
    for spec in specs:
        reg.register(spec)


def register_control_tools(reg: Any, app: Any) -> None:
    """Register the remaining natural-language control-plane surface."""
    _register_ops_control_tools(reg, app)
    _register_studio_control_tools(reg, app)
    _register_mcp_control_tools(reg, app)
    _register_credential_control_tools(reg, app)
    _register_llm_control_tools(reg, app)
