"""On-demand tool exposure routing.

The model never receives the whole tool catalog in its system prompt or native
schema list.  A turn starts with only the small intent-relevant bundles plus the
two discovery meta-tools; `tool_search` / `tool_load` can expand the loaded set
for later steps in the same session.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence

META_TOOLS: tuple[str, ...] = ("tool_search", "tool_load")
ALWAYS_ON: tuple[str, ...] = ("platform_health",)

# intent -> (user-language hints, tool names)
_TOOL_BUNDLES: dict[str, tuple[tuple[str, ...], tuple[str, ...]]] = {
    "ops_service": (
        (
            "服务",
            "运维",
            "启动",
            "注册",
            "部署",
            "重启",
            "停止",
            "runbook",
            "巡检",
            "漂移",
            "执行单",
            "执行记录",
            "运维总览",
            "回滚",
            "下线",
            "ops_",
        ),
        (
            "ops_overview",
            "ops_list_services",
            "ops_inspect_service",
            "ops_detect_drift",
            "ops_list_runbooks",
            "ops_trigger_runbook",
            "ops_list_executions",
            "ops_get_execution",
            "ops_decide_execution",
            "ops_list_signals",
            "ops_register_service",
            "ops_update_service",
            "ops_delete_service",
            "ops_start_service",
        ),
    ),
    "ops_incident": (
        ("故障", "事故", "incident", "根因", "自愈", "调查", "复盘", "remediate", "investigate"),
        (
            "ops_list_incidents",
            "ops_get_incident",
            "ops_create_incident",
            "ops_delete_incident",
            "ops_investigate_incident",
            "ops_remediate_incident",
            "ops_resolve_incident",
        ),
    ),
    "studio": (
        (
            "接口",
            "openapi",
            "api 测试",
            "api测试",
            "测试项目",
            "测试用例",
            "用例",
            "契约",
            "合规",
            "studio",
            "接口文档",
            "链路",
            "测试运行",
            "测试报告",
            "诊断",
            "回归",
            "导入",
            "生成",
        ),
        (
            "studio_onboard_and_run",
            "studio_get_project",
            "studio_update_project",
            "studio_delete_project",
            "studio_get_cases",
            "studio_save_cases",
            "studio_plan_run",
            "studio_list_runs",
            "studio_get_run",
            "studio_fork_run",
            "studio_get_report",
            "studio_list_projects",
            "studio_create_project",
            "studio_import_spec",
            "studio_compliance_audit",
            "studio_generate_cases",
            "studio_generate_flow",
            "studio_start_run",
            "studio_decide_run",
            "studio_diagnose_run",
        ),
    ),
    "environment": (
        ("mcp", "环境", "扩展服务", "工具源", "environment", "probe-all", "probe_all"),
        (
            "mcp_list_environments",
            "mcp_save_environment",
            "mcp_delete_environment",
            "mcp_set_environment_enabled",
            "mcp_disable_all_environments",
            "mcp_ping_environment",
            "mcp_start_environment",
            "mcp_probe_all_environments",
        ),
    ),
    "credential": (
        ("凭据", "credential", "密钥", "secret", "鉴权", "授权头", "env_ref"),
        ("credentials_list", "credentials_save", "credentials_delete"),
    ),
    "llm": (
        ("模型提供方", "provider", "llm", "模型配置", "默认模型", "ollama", "deepseek", "模型切换", "api key"),
        (
            "llm_provider_save",
            "llm_provider_set_default",
            "llm_provider_test",
            "llm_provider_delete",
            "platform_list_llms",
        ),
    ),
    "context": (
        ("上下文", "context", "compact", "压缩历史", "压缩会话", "prefix", "前缀"),
        ("context_list_sessions", "context_inspect_session", "context_compact_session"),
    ),
    "analytics": (
        ("工作台", "workbench", "活动账本", "活动统计", "通过率", "analytics", "活动"),
        ("analytics_workbench_summary", "analytics_activity"),
    ),
    "runs": (
        (
            "运行账本",
            "运行记录",
            "运行详情",
            "运行列表",
            "run_id",
            "console",
            "verify",
            "export",
            "校验运行",
            "导出运行",
            "证据包",
        ),
        (
            "platform_list_runs",
            "platform_get_run",
            "platform_get_run_console",
            "platform_verify_run",
            "platform_export_run",
        ),
    ),
    "platform": (
        (
            "日志",
            "log",
            "产物",
            "artifact",
            "健康",
            "health",
            "平台状态",
            "会话列表",
            "历史会话",
            "会话记录",
            "copilot 会话",
            "copilot会话",
        ),
        (
            "platform_get_logs",
            "platform_read_artifact",
            "platform_health",
            "platform_list_llms",
            "copilot_list_sessions",
            "copilot_get_session",
        ),
    ),
    "filesystem": (
        ("文件", "file", "目录", "读取", "写入", "新建文件", "删除文件", "fs_", "txt", "读取文件"),
        ("fs_list", "fs_read", "fs_write"),
    ),
    "overview": (
        ("总览", "概览", "汇总", "整体", "状态", "最近", "情况", "工作台"),
        (
            "platform_health",
            "analytics_workbench_summary",
            "analytics_activity",
            "ops_overview",
            "platform_list_runs",
        ),
    ),
}


def initial_tool_names(
    user_message: str,
    available_names: Sequence[str] | set[str] | frozenset[str],
    categories_by_name: Mapping[str, str] | None = None,
) -> set[str]:
    """Select intent-relevant tools without ever touching the full catalog by default."""
    available = set(available_names)
    text = (user_message or "").lower()
    selected = set(ALWAYS_ON) & available
    for _intent, (keywords, tools) in _TOOL_BUNDLES.items():
        if any(keyword.lower() in text for keyword in keywords):
            selected.update(name for name in tools if name in available)
    if any(keyword in text for keyword in ("mcp", "外部工具", "扩展工具")):
        for name in available:
            if name.startswith("mcp_") or (categories_by_name or {}).get(name) == "mcp":
                selected.add(name)
    selected.update(name for name in META_TOOLS if name in available)
    return selected
