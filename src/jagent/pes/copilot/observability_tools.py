"""观测/运行账本/日志/产物/会话查询的自然语言工具。

这些是控制面之外剩余的只读能力：统一运行账本、活动统计、工作台聚合、
内存日志、产物读取、上下文/Copilot 会话查询。写操作已有专门工具。
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from ..analytics import group_events_by_run, query_activity
from ..compat import console_view, export_view, run_view, runs_page, verify_view
from .spec import ToolSpec, require_str


def _bounded_int(args: Mapping[str, Any], key: str, default: int, lo: int, hi: int) -> int:
    raw = args.get(key, default)
    if raw in (None, ""):
        return default
    try:
        value = int(raw)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{key} 必须是整数") from exc
    return max(lo, min(hi, value))


def _events_or_raise(app: Any, run_id: str) -> list[Any]:
    events = app.store.read(run_id=run_id)
    if not events:
        raise ValueError(f"unknown run: {run_id}")
    return list(events)


def _workbench_summary(app: Any) -> dict[str, Any]:
    act = query_activity(app.store, page=1, page_size=1)
    chat_sessions = app.copilot_engine.list_sessions() if app.copilot_engine else []
    ctx_sessions = (
        [app.context_assembler.inspect_session(sid) for sid in app.context_log_store.list_sessions()]
        if app.context_assembler and app.context_log_store
        else []
    )
    ops_ov = app.proactive_monitor.build_overview() if app.proactive_monitor else {}
    executions = app.ops_store.list_executions() if app.ops_store else []
    projects = app.api_projects.list_projects() if app.api_projects else []
    runs_count = sum(len(app.api_projects.list_runs(str(p.get("id") or ""))) for p in projects)
    return {
        "copilot": {
            "sessions_count": len(chat_sessions),
            "messages_count": sum(int(s.get("message_count") or 0) for s in chat_sessions),
            "tools_count": len(app.copilot_engine.registry.list_specs()) if app.copilot_engine else 0,
            "tools_count_note": "tools_count 是注册工具总数；每轮实际按需加载给模型的只是相关子集",
        },
        "context": {
            "sessions_count": len(ctx_sessions),
            "total_tokens_est": sum(int(s.get("total_tokens_est") or 0) for s in ctx_sessions),
            "compactions_count": sum(int(s.get("compactions_count") or 0) for s in ctx_sessions),
        },
        "ops": {
            "services_total": int(ops_ov.get("services_total") or 0),
            "pending_approvals_count": int(ops_ov.get("pending_approvals_count") or 0),
            "active_incidents_count": int(ops_ov.get("active_incidents_count") or 0),
            "executions_total": len(executions),
        },
        "api_studio": {
            "projects_count": len(projects),
            "operations_count": sum(len(p.get("operations") or ()) for p in projects),
            "runs_count": runs_count,
        },
        "activity": dict(act.get("summary") or {}),
    }


def register_observability_tools(reg: Any, app: Any) -> None:  # noqa: C901
    def _analytics_activity(args: Mapping[str, Any]) -> dict[str, Any]:
        return query_activity(
            app.store,
            status=str(args.get("status") or ""),
            q=str(args.get("q") or ""),
            page=_bounded_int(args, "page", 1, 1, 100000),
            page_size=_bounded_int(args, "page_size", 20, 1, 200),
        )

    def _list_runs(args: Mapping[str, Any]) -> dict[str, Any]:
        return runs_page(group_events_by_run(app.store), limit=_bounded_int(args, "limit", 20, 1, 200))

    def _run_view(args: Mapping[str, Any]) -> dict[str, Any]:
        return run_view(_events_or_raise(app, require_str(args, "run_id")))

    def _run_console(args: Mapping[str, Any]) -> dict[str, Any]:
        return console_view(_events_or_raise(app, require_str(args, "run_id")))

    def _run_verify(args: Mapping[str, Any]) -> dict[str, Any]:
        return verify_view(_events_or_raise(app, require_str(args, "run_id")))

    def _run_export(args: Mapping[str, Any]) -> dict[str, Any]:
        return export_view(_events_or_raise(app, require_str(args, "run_id")))

    def _get_logs(args: Mapping[str, Any]) -> dict[str, Any]:
        after = _bounded_int(args, "after", -1, -1, 2_147_483_647)
        limit = _bounded_int(args, "limit", 100, 1, 300)
        items, _latest = app.log_buffer.since(after)
        page = items[:limit]
        next_cursor = int(page[-1]["id"]) if page else after
        return {
            "logs": page,
            "count": len(page),
            "next_cursor": next_cursor,
            "has_more": len(items) > len(page),
        }

    def _read_artifact(args: Mapping[str, Any]) -> dict[str, Any]:
        if app.artifacts is None:
            raise RuntimeError("artifact store unavailable")
        artifact_id = require_str(args, "artifact_id")
        max_chars = _bounded_int(args, "max_chars", 12_000, 200, 50_000)
        data = app.artifacts.get_bytes(artifact_id)
        text = data.decode("utf-8", errors="replace")
        return {
            "artifact_id": artifact_id,
            "size_bytes": len(data),
            "truncated": len(text) > max_chars,
            "text": text[:max_chars],
        }

    def _context_list(args: Mapping[str, Any]) -> dict[str, Any]:
        if app.context_assembler is None or app.context_log_store is None:
            raise RuntimeError("context subsystem unavailable")
        sessions = [app.context_assembler.inspect_session(sid) for sid in app.context_log_store.list_sessions()]
        return {"sessions": sessions}

    def _copilot_list(args: Mapping[str, Any]) -> dict[str, Any]:
        if app.copilot_engine is None:
            raise RuntimeError("copilot engine unavailable")
        return {"sessions": app.copilot_engine.list_sessions()}

    def _copilot_get(args: Mapping[str, Any]) -> dict[str, Any]:
        if app.copilot_engine is None:
            raise RuntimeError("copilot engine unavailable")
        session_id = require_str(args, "session_id")
        limit = _bounded_int(args, "limit", 20, 1, 200)
        detail = dict(app.copilot_engine.get_session(session_id))
        messages = list(detail.get("messages") or [])
        detail["messages"] = messages[-limit:]
        detail["returned_messages"] = len(detail["messages"])
        detail["total_messages"] = len(messages)
        return detail

    specs = [
        ToolSpec(
            name="platform_health",
            category="platform",
            description="查看平台健康状态、策略版本与当前默认模型名。",
            parameters={},
            is_write=False,
            handler=lambda _a: {"ok": True, "policy": "pes-v2", "model": app.model_name or "none"},
        ),
        ToolSpec(
            name="analytics_workbench_summary",
            category="analytics",
            description=(
                "查看全业务工作台聚合：Copilot 会话/消息/工具数，上下文会话/Token/压缩数，"
                "Ops 服务/待审批/活跃故障/执行总数，API Studio 项目/接口/运行数，活动汇总。"
            ),
            parameters={},
            is_write=False,
            handler=lambda _a: _workbench_summary(app),
        ),
        ToolSpec(
            name="analytics_activity",
            category="analytics",
            description=(
                "查询统一运行活动账本（分页）：按 status 过滤、按 q 搜索标题/运行 ID，"
                "返回 summary、status_distribution、trend、items。"
            ),
            parameters={
                "status": "可选状态过滤，如 completed/failed/waiting_human/cancelled",
                "q": "可选标题或运行 ID 关键词",
                "page": "可选页码，默认 1",
                "page_size": "可选每页条数，默认 20，最大 200",
            },
            parameter_types={"page": "integer", "page_size": "integer"},
            is_write=False,
            handler=lambda a: _analytics_activity(a),
        ),
        ToolSpec(
            name="platform_list_runs",
            category="runs",
            description=(
                "查看统一运行账本（/api/runs）：按时间倒序列出 API 测试、Runbook 等运行的"
                "状态、耗时、Token、工具与摘要。"
            ),
            parameters={"limit": "可选返回条数，默认 20，最大 200"},
            parameter_types={"limit": "integer"},
            is_write=False,
            handler=lambda a: _list_runs(a),
        ),
        ToolSpec(
            name="platform_get_run",
            category="runs",
            description="查看统一运行账本中某个 run_id 的完整事件投影（状态、计划、步骤、结果、摘要）。",
            parameters={"run_id": "运行 ID（必填）"},
            is_write=False,
            handler=lambda a: _run_view(a),
        ),
        ToolSpec(
            name="platform_get_run_console",
            category="runs",
            description="查看某个统一运行账本 run_id 的 Console 视图。",
            parameters={"run_id": "运行 ID（必填）"},
            is_write=False,
            handler=lambda a: _run_console(a),
        ),
        ToolSpec(
            name="platform_verify_run",
            category="runs",
            description="查看某个统一运行账本 run_id 的验证视图（步骤断言/验证结果）。",
            parameters={"run_id": "运行 ID（必填）"},
            is_write=False,
            handler=lambda a: _run_verify(a),
        ),
        ToolSpec(
            name="platform_export_run",
            category="runs",
            description="导出某个统一运行账本 run_id 的完整事件/证据包。",
            parameters={"run_id": "运行 ID（必填）"},
            is_write=False,
            handler=lambda a: _run_export(a),
        ),
        ToolSpec(
            name="platform_get_logs",
            category="platform",
            description="读取平台运行日志缓存的后续条目，可游标分页；返回 next_cursor 供下次 after 使用。",
            parameters={
                "after": "可选游标，默认 -1 从头；传入上一条返回的 next_cursor 继续",
                "limit": "可选每页条数，默认 100，最大 300",
            },
            parameter_types={"after": "integer", "limit": "integer"},
            is_write=False,
            handler=lambda a: _get_logs(a),
        ),
        ToolSpec(
            name="platform_read_artifact",
            category="platform",
            description="按 artifact_id（SHA256）读取已落盘产物的文本内容（受 max_chars 截断，hex 校验失败会报错）。",
            parameters={"artifact_id": "产物 ID（必填）", "max_chars": "可选最多返回字符数，默认 12000，最大 50000"},
            parameter_types={"max_chars": "integer"},
            is_write=False,
            handler=lambda a: _read_artifact(a),
        ),
        ToolSpec(
            name="context_list_sessions",
            category="context",
            description=(
                "列出所有上下文管理会话的 inspect 摘要（事件数、请求数、压缩数、prefix hash、预算、derived 预览）。"
            ),
            parameters={},
            is_write=False,
            handler=lambda a: _context_list(a),
        ),
        ToolSpec(
            name="copilot_list_sessions",
            category="platform",
            description="列出 Copilot 对话会话的标题、消息数、更新时间、上下文统计。",
            parameters={},
            is_write=False,
            handler=lambda a: _copilot_list(a),
        ),
        ToolSpec(
            name="copilot_get_session",
            category="platform",
            description="查看指定 Copilot 会话的摘要、最近 N 条消息和上下文统计（只读）。",
            parameters={"session_id": "Copilot 会话 ID（必填）", "limit": "可选返回最近消息条数，默认 20，最大 200"},
            parameter_types={"limit": "integer"},
            is_write=False,
            handler=lambda a: _copilot_get(a),
        ),
    ]
    for spec in specs:
        reg.register(spec)
