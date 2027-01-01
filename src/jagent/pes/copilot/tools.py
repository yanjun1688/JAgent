"""JAgent 全业务能力确定性工具注册表（Ops + API Studio + Platform/Context）。"""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

from ..api_studio import (
    fetch_spec_from_url,
    generate_flow_cases,
    generate_test_cases,
    parse_openapi_spec,
    run_compliance_audit,
)
from ..api_studio_runner import build_execution_plan, diagnose_run
from .control_tools import register_control_tools
from .fs_tools import register_fs_tools
from .mcp_bridge import McpToolBridge
from .observability_tools import register_observability_tools
from .spec import ToolSpec, coerce_bool, coerce_mapping, require_str

_PENDING_APPROVAL_STATUSES = frozenset({"awaiting_approval", "pending_approval", "waiting_human"})


def _normalize_pending_result(result: Any) -> Any:
    """Present every pending-approval state with one model/UI-friendly status."""
    if not isinstance(result, Mapping):
        return result
    data = result.get("data")
    if not isinstance(data, Mapping) or str(data.get("status") or "") not in _PENDING_APPROVAL_STATUSES:
        return result
    original = str(data.get("status") or "")
    normalized = {**dict(data), "status": "awaiting_approval", "original_status": original}
    return {
        **dict(result),
        "ok": True,
        "verified": False,
        "verification_detail": "等待人工审批确认",
        "data": normalized,
    }


class CopilotToolRegistry:
    """Fail-Closed 工具白名单注册表（支持静态内置工具 + 动态 MCP 外部工具）。"""

    def __init__(
        self,
        *,
        dynamic_provider: Callable[[], list[ToolSpec]] | None = None,
        on_invalidate: Callable[[], None] | None = None,
    ) -> None:
        self._specs: dict[str, ToolSpec] = {}
        self._dynamic_provider = dynamic_provider
        self._on_invalidate = on_invalidate
        self._mcp_bridge: McpToolBridge | None = None

    def set_dynamic_provider(
        self,
        provider: Callable[[], list[ToolSpec]] | None,
        on_invalidate: Callable[[], None] | None = None,
        *,
        bridge: McpToolBridge | None = None,
    ) -> None:
        self._dynamic_provider = provider
        self._on_invalidate = on_invalidate
        self._mcp_bridge = bridge

    def mcp_health_snapshot(self) -> dict[str, dict[str, Any]]:
        return self._mcp_bridge.health_snapshot() if self._mcp_bridge is not None else {}

    def record_mcp_probe(self, name: str, *, ok: bool, tools_count: int, detail: str, url: str) -> None:
        if self._mcp_bridge is not None:
            self._mcp_bridge.record_probe(name, ok=ok, tools_count=tools_count, detail=detail, url=url)

    def mcp_offline_summary(self) -> str:
        return self._mcp_bridge.offline_summary_text() if self._mcp_bridge is not None else ""

    def invalidate_dynamic(self) -> None:
        if self._on_invalidate is not None:
            self._on_invalidate()

    def register(self, spec: ToolSpec) -> None:
        self._specs[spec.name] = spec

    def _all_specs(self) -> dict[str, ToolSpec]:
        merged: dict[str, ToolSpec] = {}
        if self._dynamic_provider is not None:
            for item in self._dynamic_provider():
                merged[item.name] = item
        merged.update(self._specs)
        return merged

    def list_specs(self) -> list[dict[str, Any]]:
        specs = self._all_specs()
        return [specs[k].to_public_dict() for k in sorted(specs)]

    def catalog_text(self) -> str:
        specs = self._all_specs()
        lines: list[str] = []
        for k in sorted(specs):
            s = specs[k]
            params = ", ".join(f"{pk}: {pv}" for pk, pv in s.parameters.items()) or "无参数"
            tag = "[需审批/写操作]" if s.is_write else "[只读]"
            lines.append(f"- {s.name} ({s.category}) {tag}: {s.description} | 参数: {params}")
        return "\n".join(lines)

    def to_openai_tools(self) -> list[dict[str, Any]]:
        specs = self._all_specs()
        out: list[dict[str, Any]] = []
        for k in sorted(specs):
            s = specs[k]
            props = {
                pk: {"type": s.parameter_types.get(pk, "string"), "description": pv} for pk, pv in s.parameters.items()
            }
            out.append(
                {
                    "type": "function",
                    "function": {
                        "name": s.name,
                        "description": s.description,
                        "parameters": {"type": "object", "properties": props},
                    },
                }
            )
        return out

    def execute(self, name: str, args: Mapping[str, Any] | None = None) -> dict[str, Any]:
        spec = self._all_specs().get(name.strip())
        if spec is None:
            return {
                "ok": False,
                "verified": False,
                "verification_detail": "未知工具",
                "tool": name,
                "error": f"未知工具: {name}",
            }
        arg_map = dict(args or {})
        try:
            data = spec.handler(arg_map)
        except (KeyError, ValueError, RuntimeError, OSError, TypeError) as exc:
            return {
                "ok": False,
                "verified": False,
                "verification_detail": str(exc),
                "tool": spec.name,
                "error": str(exc),
            }
        pending = _normalize_pending_result({"ok": True, "data": data})
        pending_data = pending.get("data")
        if isinstance(pending_data, Mapping) and pending_data.get("status") == "awaiting_approval":
            return {
                "ok": True,
                "verified": False,
                "verification_detail": "等待人工审批确认",
                "tool": spec.name,
                "data": pending_data,
            }
        if spec.post_verify is not None:
            verified, detail = spec.post_verify(arg_map, data)
            out: dict[str, Any] = {
                "ok": bool(verified),
                "verified": bool(verified),
                "verification_detail": detail,
                "tool": spec.name,
                "data": data,
            }
            if not verified:
                out["error"] = detail
            return out
        if isinstance(data, Mapping) and data.get("status") == "awaiting_approval":
            return {
                "ok": True,
                "verified": False,
                "verification_detail": "等待人工审批确认",
                "tool": spec.name,
                "data": data,
            }
        return {"ok": True, "verified": True, "verification_detail": "执行成功", "tool": spec.name, "data": data}


_require_str = require_str


def _verify_exec_or_run(_args: Mapping[str, Any], data: Any) -> tuple[bool, str]:
    if not isinstance(data, Mapping):
        return False, "返回格式非映射"
    status = str(data.get("status") or "").lower()
    if status in _PENDING_APPROVAL_STATUSES:
        return False, "等待人工审批确认"
    if status in ("failed", "rejected", "cancelled"):
        return False, f"执行未成功 (status={status})"
    return True, f"状态核验通过 (status={status or 'ok'})"


def _register_ops_tools(reg: CopilotToolRegistry, app: Any) -> None:
    ops_specs = [
        ToolSpec(
            name="ops_overview",
            category="ops",
            description="获取运维总览（服务数、待审批执行、活跃故障、近期信号）。",
            parameters={},
            is_write=False,
            handler=lambda _a: dict(app.proactive_monitor.build_overview()),
        ),
        ToolSpec(
            name="ops_list_services",
            category="ops",
            description="列出所有已纳管的被测/运维服务。",
            parameters={},
            is_write=False,
            handler=lambda _a: {"services": [s.to_dict() for s in app.ops_store.list_services()]},
        ),
        ToolSpec(
            name="ops_inspect_service",
            category="ops",
            description="对指定服务执行健康巡检与 SLA 延迟预测。",
            parameters={"service_id": "服务 ID"},
            is_write=False,
            handler=lambda a: dict(app.proactive_monitor.inspect_service(_require_str(a, "service_id"))),
        ),
        ToolSpec(
            name="ops_detect_drift",
            category="ops",
            description="检测服务实时 OpenAPI 契约与基线之间的漂移。",
            parameters={"service_id": "服务 ID"},
            is_write=False,
            handler=lambda a: dict(app.proactive_monitor.check_schema_drift(_require_str(a, "service_id"))),
        ),
        ToolSpec(
            name="ops_list_runbooks",
            category="ops",
            description="列出可用运维 Runbook 列表。",
            parameters={},
            is_write=False,
            handler=lambda _a: {"runbooks": app.runbook_engine.list_specs()},
        ),
        ToolSpec(
            name="ops_trigger_runbook",
            category="ops",
            description="触发运维 Runbook（写操作会进入待审批状态并返回 exec_id）。",
            parameters={"service_id": "服务 ID", "runbook_id": "Runbook ID", "params": "可选参数字典"},
            parameter_types={"params": "object"},
            is_write=True,
            handler=lambda a: dict(
                app.runbook_engine.trigger(
                    _require_str(a, "service_id"),
                    _require_str(a, "runbook_id"),
                    coerce_mapping(a.get("params"), "params"),
                ).to_dict()
            ),
            post_verify=_verify_exec_or_run,
        ),
        ToolSpec(
            name="ops_list_executions",
            category="ops",
            description="列出 Runbook 执行与待审批记录。",
            parameters={"service_id": "可选服务 ID"},
            is_write=False,
            handler=lambda a: {
                "executions": [
                    e.to_dict() for e in app.ops_store.list_executions(service_id=str(a.get("service_id") or ""))
                ]
            },
        ),
        ToolSpec(
            name="ops_decide_execution",
            category="ops",
            description=(
                "审批或拒绝待确认的 Runbook 执行。只有用户当前消息明确回复「批准」或「拒绝」后，"
                "引擎才会放行；模型不得自行决定。"
            ),
            parameters={"exec_id": "执行 ID", "decision": "approve 或 reject", "comment": "可选备注"},
            is_write=True,
            handler=lambda a: dict(
                app.runbook_engine.decide(
                    _require_str(a, "exec_id"),
                    decision=_require_str(a, "decision"),
                    comment=str(a.get("comment") or ""),
                ).to_dict()
            ),
            post_verify=_verify_exec_or_run,
        ),
    ]
    for spec in ops_specs:
        reg.register(spec)


def _register_ops_incident_tools(reg: CopilotToolRegistry, app: Any) -> None:
    specs = [
        ToolSpec(
            name="ops_list_incidents",
            category="ops",
            description="列出运维故障单。",
            parameters={"service_id": "可选服务 ID"},
            is_write=False,
            handler=lambda a: {
                "incidents": [
                    i.to_dict() for i in app.ops_store.list_incidents(service_id=str(a.get("service_id") or ""))
                ]
            },
        ),
        ToolSpec(
            name="ops_create_incident",
            category="ops",
            description="创建运维故障单。",
            parameters={"service_id": "服务 ID", "title": "故障标题", "severity": "info/warn/critical"},
            is_write=True,
            handler=lambda a: dict(
                app.incident_engine.create_incident(
                    _require_str(a, "service_id"),
                    title=_require_str(a, "title"),
                    severity=str(a.get("severity") or "warn"),
                ).to_dict()
            ),
        ),
        ToolSpec(
            name="ops_investigate_incident",
            category="ops",
            description="启动 AIOps 故障调查，聚合证据并由 LLM 给出根因与建议 Runbook。",
            parameters={"incident_id": "故障单 ID"},
            is_write=False,
            handler=lambda a: dict(app.incident_engine.investigate(_require_str(a, "incident_id")).to_dict()),
        ),
        ToolSpec(
            name="ops_remediate_incident",
            category="ops",
            description="按故障调查建议执行自愈动作。",
            parameters={"incident_id": "故障单 ID"},
            is_write=True,
            handler=lambda a: dict(app.incident_engine.remediate(_require_str(a, "incident_id")).to_dict()),
        ),
        ToolSpec(
            name="ops_resolve_incident",
            category="ops",
            description="将故障单标记为已解决。",
            parameters={"incident_id": "故障单 ID"},
            is_write=True,
            handler=lambda a: dict(app.incident_engine.resolve(_require_str(a, "incident_id")).to_dict()),
        ),
    ]
    for spec in specs:
        reg.register(spec)


def _studio_import_handler(app: Any, args: Mapping[str, Any]) -> dict[str, Any]:
    pid = _require_str(args, "project_id")
    proj = app.api_projects.get_project(pid)
    if proj is None:
        raise KeyError(f"project not found: {pid}")
    url = str(args.get("url") or "").strip()
    content = str(args.get("content") or "").strip()
    raw = fetch_spec_from_url(url) if url else content
    if not raw:
        raise ValueError("必须提供 content 或 url")
    parsed = parse_openapi_spec(raw)
    patch: dict[str, Any] = {**parsed}
    if not proj.get("base_url") and parsed.get("servers"):
        patch["base_url"] = str(parsed["servers"][0]).rstrip("/")
    return dict(app.api_projects.update_project(pid, patch))


def _studio_start_run_handler(app: Any, args: Mapping[str, Any]) -> dict[str, Any]:
    pid = _require_str(args, "project_id")
    proj = app.api_projects.get_project(pid)
    if proj is None:
        raise KeyError(f"project not found: {pid}")
    cases = app.api_projects.get_cases(pid)
    require_approval = coerce_bool(args.get("require_write_approval"), True)
    plan = build_execution_plan(
        cases,
        base_url=str(proj.get("base_url") or ""),
        credential_id=str(proj.get("credential_id") or ""),
        require_write_approval=require_approval,
    )
    return dict(app.api_studio_runner.start_run(pid, plan, require_write_approval=require_approval))


def _register_studio_tools(reg: CopilotToolRegistry, app: Any) -> None:
    specs = [
        ToolSpec(
            name="studio_list_projects",
            category="api_studio",
            description="列出所有 API Studio 测试项目。",
            parameters={},
            is_write=False,
            handler=lambda _a: {"projects": app.api_projects.list_projects()},
        ),
        ToolSpec(
            name="studio_create_project",
            category="api_studio",
            description="创建新的 API 测试项目。",
            parameters={
                "name": "项目名称",
                "base_url": "目标服务基地址",
                "credential_id": "可选，鉴权凭据 ID",
                "service_id": "可选，关联的 Ops 服务 ID",
            },
            is_write=True,
            handler=lambda a: dict(
                app.api_projects.create_project(
                    name=_require_str(a, "name"),
                    base_url=str(a.get("base_url") or ""),
                    credential_id=str(a.get("credential_id") or ""),
                    service_id=str(a.get("service_id") or ""),
                )
            ),
        ),
        ToolSpec(
            name="studio_import_spec",
            category="api_studio",
            description="为 API 项目导入 OpenAPI 契约（支持 url 或 content）。",
            parameters={"project_id": "项目 ID", "url": "可选 OpenAPI URL", "content": "可选 OpenAPI JSON/YAML"},
            is_write=True,
            handler=lambda a: _studio_import_handler(app, a),
        ),
        ToolSpec(
            name="studio_compliance_audit",
            category="api_studio",
            description="对 API 项目执行 OpenAPI 合规审计。",
            parameters={"project_id": "项目 ID"},
            is_write=False,
            handler=lambda a: _studio_compliance(app, _require_str(a, "project_id")),
        ),
        ToolSpec(
            name="studio_generate_cases",
            category="api_studio",
            description="为 API 项目批量生成 4 维测试用例并保存。",
            parameters={"project_id": "项目 ID", "custom_instructions": "可选额外约束"},
            is_write=True,
            handler=lambda a: _studio_gen_cases(app, a),
        ),
        ToolSpec(
            name="studio_generate_flow",
            category="api_studio",
            description="为 API 项目生成端到端业务链路用例并保存。",
            parameters={"project_id": "项目 ID", "goal": "可选链路目标"},
            is_write=True,
            handler=lambda a: _studio_gen_flow(app, a),
        ),
        ToolSpec(
            name="studio_start_run",
            category="api_studio",
            description="启动 API 测试运行（写用例默认触发人工审批门禁）。",
            parameters={"project_id": "项目 ID", "require_write_approval": "可选 bool，默认 true"},
            parameter_types={"require_write_approval": "boolean"},
            is_write=True,
            handler=lambda a: _studio_start_run_handler(app, a),
            post_verify=_verify_exec_or_run,
        ),
        ToolSpec(
            name="studio_decide_run",
            category="api_studio",
            description=(
                "审批或拒绝暂停中的 API 测试运行。只有用户当前消息明确回复「批准」或「拒绝」后，"
                "引擎才会放行；模型不得自行决定。"
            ),
            parameters={"run_id": "运行 ID", "decision": "approve 或 reject"},
            is_write=True,
            handler=lambda a: dict(
                app.api_studio_runner.decide_run(_require_str(a, "run_id"), decision=_require_str(a, "decision"))
            ),
            post_verify=_verify_exec_or_run,
        ),
        ToolSpec(
            name="studio_diagnose_run",
            category="api_studio",
            description="对失败的 API 测试运行执行 AI 根因诊断。",
            parameters={"run_id": "运行 ID"},
            is_write=False,
            handler=lambda a: _studio_diagnose(app, _require_str(a, "run_id")),
        ),
    ]
    for spec in specs:
        reg.register(spec)


def _studio_compliance(app: Any, pid: str) -> dict[str, Any]:
    proj = app.api_projects.get_project(pid)
    if proj is None:
        raise KeyError(f"project not found: {pid}")
    report = run_compliance_audit(proj, model=app.model, assembler=getattr(app, "context_assembler", None))
    app.api_projects.update_project(pid, {"compliance": report})
    return report


def _studio_gen_cases(app: Any, args: Mapping[str, Any]) -> dict[str, Any]:
    pid = _require_str(args, "project_id")
    proj = app.api_projects.get_project(pid)
    if proj is None:
        raise KeyError(f"project not found: {pid}")
    cases = generate_test_cases(
        proj,
        custom_instructions=str(args.get("custom_instructions") or ""),
        model=app.model,
        assembler=getattr(app, "context_assembler", None),
    )
    app.api_projects.save_cases(pid, cases)
    return {"count": len(cases), "cases": cases}


def _studio_gen_flow(app: Any, args: Mapping[str, Any]) -> dict[str, Any]:
    pid = _require_str(args, "project_id")
    proj = app.api_projects.get_project(pid)
    if proj is None:
        raise KeyError(f"project not found: {pid}")
    cases = generate_flow_cases(
        proj,
        goal=str(args.get("goal") or ""),
        model=app.model,
        assembler=getattr(app, "context_assembler", None),
    )
    app.api_projects.save_cases(pid, cases)
    return {"count": len(cases), "cases": cases}


def _studio_diagnose(app: Any, run_id: str) -> dict[str, Any]:
    doc = app.api_projects.get_run(run_id)
    if doc is None:
        raise KeyError(f"run not found: {run_id}")
    text = diagnose_run(doc, model=app.model, assembler=getattr(app, "context_assembler", None))
    app.api_projects.save_run({**doc, "diagnosis": text})
    return {"run_id": run_id, "diagnosis": text}


def _register_platform_tools(reg: CopilotToolRegistry, app: Any) -> None:
    specs = [
        ToolSpec(
            name="platform_list_llms",
            category="platform",
            description="查看已配置的 BYO-LLM 模型提供方与当前默认模型。",
            parameters={},
            is_write=False,
            handler=lambda _a: {
                "active_model": app.model_name or "none",
                "providers": [p.to_public_dict() for p in app.llm_providers.list_providers()]
                if app.llm_providers
                else [],
            },
        ),
        ToolSpec(
            name="context_inspect_session",
            category="context",
            description="查看指定会话的上下文分段构成、前缀哈希与 Token 估算。",
            parameters={"session_id": "会话 ID"},
            is_write=False,
            handler=lambda a: dict(app.context_assembler.inspect_session(_require_str(a, "session_id"))),
        ),
        ToolSpec(
            name="context_compact_session",
            category="context",
            description="对指定会话执行非破坏性历史压缩。",
            parameters={"session_id": "会话 ID"},
            is_write=True,
            handler=lambda a: _compact_session(app, _require_str(a, "session_id")),
        ),
    ]
    for spec in specs:
        reg.register(spec)


def _compact_session(app: Any, session_id: str) -> dict[str, Any]:
    res = app.compaction_service.compact_now(session_id)
    if res is None:
        return {"session_id": session_id, "compacted": False, "summary": "", "compacted_events": 0}
    return {
        "session_id": session_id,
        "compacted": True,
        "summary": res.summary,
        "compacted_events": res.compacted_events,
        "tokens_saved_est": res.tokens_saved_est,
    }


def build_default_registry(app: Any) -> CopilotToolRegistry:
    """构建并注册全量 JAgent 业务能力工具（Ops + API Studio + 文件系统 + MCP + 平台上下文）。"""
    reg = CopilotToolRegistry()
    _register_ops_tools(reg, app)
    _register_ops_incident_tools(reg, app)
    _register_studio_tools(reg, app)
    _register_platform_tools(reg, app)
    register_control_tools(reg, app)
    register_observability_tools(reg, app)
    register_fs_tools(reg, Path.cwd())
    if getattr(app, "environments", None) is not None:
        bridge = McpToolBridge(app.environments)
        reg.set_dynamic_provider(bridge.list_specs, bridge.invalidate, bridge=bridge)
    return reg


def summarize_tool_result(result: Mapping[str, Any]) -> str:
    """生成紧凑的人类可读工具执行摘要。"""
    if not result.get("ok"):
        return f"执行失败：{result.get('error') or '未知错误'}"
    data = result.get("data")
    if isinstance(data, Mapping):
        if data.get("status") == "awaiting_approval":
            return "已触发人工审批门禁（awaiting_approval），请在卡片中确认或拒绝。"
        if "count" in data:
            return f"执行成功，共 {data['count']} 项。"
        if "services" in data and isinstance(data["services"], list):
            return f"共纳管 {len(data['services'])} 个服务。"
        if "projects" in data and isinstance(data["projects"], list):
            return f"共 {len(data['projects'])} 个 API 项目。"
    return json.dumps(data, ensure_ascii=False)
