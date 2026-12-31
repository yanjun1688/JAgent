"""MCP 外部工具动态发现与执行桥接器（实时同步 EnvironmentStore 中已启用的 MCP 服务）。"""

from __future__ import annotations

import logging
import re
import threading
import time
from collections.abc import Mapping
from concurrent.futures import ThreadPoolExecutor
from typing import Any
from urllib.parse import urlparse

from ..adapters.mcp import MCPClient, MCPError
from ..net import is_local_url
from .spec import ToolSpec

_SAFE_NAME_RE = re.compile(r"[^a-zA-Z0-9_]+")
_LOG = logging.getLogger(__name__)

__all__ = ["McpToolBridge", "connected_detail", "friendly_mcp_error", "is_local_url"]


def connected_detail(tools_count: int) -> str:
    """在线状态文案唯一实现：`已连接 · N 工具`（桥接器与路由共用）。"""
    return f"已连接 · {tools_count} 工具"


def friendly_mcp_error(exc: Exception, url: str = "") -> str:
    """将底层网络/HTTP 异常翻译为用户可读的中文状态说明。"""
    raw = str(exc) or exc.__class__.__name__
    low = raw.lower()
    parsed = urlparse(url)
    port_hint = f"（端口 {parsed.port} 未监听）" if parsed.port else ""
    if "10061" in raw or "connection refused" in low or "积极拒绝" in raw:
        return f"本机服务未启动{port_hint}" if is_local_url(url) else "目标服务拒绝连接"
    if "timed out" in low or "timeout" in low:
        return "连接超时，请检查网络或代理"
    if "401" in raw or "403" in raw or "unauthorized" in low or "forbidden" in low:
        return "认证失败，请检查凭据或 API Key"
    return raw[:120]


def _normalize_tool_name(server_name: str, raw_name: str) -> str:
    srv = _SAFE_NAME_RE.sub("_", server_name.strip()).strip("_").lower() or "srv"
    tool = _SAFE_NAME_RE.sub("_", raw_name.strip()).strip("_").lower() or "tool"
    return f"mcp_{srv}_{tool}"


def _extract_params(schema: Any) -> dict[str, str]:
    if not isinstance(schema, Mapping):
        return {}
    props = schema.get("properties")
    if not isinstance(props, Mapping):
        return {}
    return {
        str(k): str(v.get("description") or v.get("type") or "参数") if isinstance(v, Mapping) else "参数"
        for k, v in props.items()
    }


class McpToolBridge:
    """从已启用 MCP 服务动态拉取工具列表并桥接 tools/call（带人话健康快照与日志降噪）。"""

    def __init__(self, environments: Any, *, ttl_s: float = 30.0, timeout_s: float = 3.0) -> None:
        self.environments = environments
        self.ttl_s = max(1.0, float(ttl_s))
        self.timeout_s = max(0.5, float(timeout_s))
        self._lock = threading.Lock()
        self._cached_at = 0.0
        self._cached_specs: list[ToolSpec] = []
        self._health: dict[str, dict[str, Any]] = {}
        self._last_logged: dict[str, tuple[str, str]] = {}

    def invalidate(self) -> None:
        with self._lock:
            self._cached_at = 0.0
            self._cached_specs = []

    def health_snapshot(self) -> dict[str, dict[str, Any]]:
        with self._lock:
            return {k: dict(v) for k, v in self._health.items()}

    def record_probe(self, name: str, *, ok: bool, tools_count: int, detail: str, url: str) -> None:
        """写入单次探测结果，供单行测试或启动后即时刷新健康快照。"""
        self._record_health(
            name,
            status="online" if ok else "offline",
            tools_count=tools_count if ok else 0,
            detail=detail,
            is_local=is_local_url(url),
        )

    def offline_summary_text(self) -> str:
        with self._lock:
            items = [
                f"{name}（{info['detail']}）"
                for name, info in sorted(self._health.items())
                if info["status"] != "online"
            ]
        return "；".join(items)

    def _record_health(self, name: str, *, status: str, tools_count: int, detail: str, is_local: bool) -> None:
        with self._lock:
            self._health[name] = {
                "status": status,
                "tools_count": tools_count,
                "detail": detail,
                "checked_at": time.time(),
            }
            prev = self._last_logged.get(name)
            cur = (status, detail)
            if prev == cur:
                return
            self._last_logged[name] = cur
        if status == "offline":
            log_fn = _LOG.info if is_local else _LOG.warning
            log_fn("MCP 服务 [%s] 当前离线：%s", name, detail)

    def _call_remote(self, server: Any, raw_name: str, args: Mapping[str, Any]) -> Any:
        with MCPClient(
            server.url,
            server.api_key,
            auth_type=server.auth_type,
            headers=server.headers,
            resolved_auth=server.resolved_auth,
        ) as client:
            client.initialize(timeout=self.timeout_s)
            return client.call(raw_name, dict(args), timeout=max(10.0, self.timeout_s))

    def _fetch_server_specs(self, server: Any) -> list[ToolSpec]:
        url = str(getattr(server, "url", "") or "")
        name = str(getattr(server, "name", "") or "unknown")
        if not url.startswith(("http://", "https://")):
            return []
        try:
            with MCPClient(
                url,
                server.api_key,
                auth_type=server.auth_type,
                headers=server.headers,
                resolved_auth=server.resolved_auth,
            ) as client:
                client.initialize(timeout=self.timeout_s)
                tools = client.list_tools(timeout=self.timeout_s)
        except (MCPError, OSError, RuntimeError, ValueError) as exc:
            detail = friendly_mcp_error(exc, url)
            self._record_health(name, status="offline", tools_count=0, detail=detail, is_local=is_local_url(url))
            return []

        out: list[ToolSpec] = []
        for item in tools:
            if not isinstance(item, Mapping) or not item.get("name"):
                continue
            raw_name = str(item["name"])
            out.append(
                ToolSpec(
                    name=_normalize_tool_name(name, raw_name),
                    category="mcp",
                    description=str(item.get("description") or f"MCP 工具 ({name}/{raw_name})"),
                    parameters=_extract_params(item.get("inputSchema") or item.get("input_schema")),
                    is_write=True,
                    handler=lambda a, srv=server, rn=raw_name: self._call_remote(srv, rn, a),  # type: ignore[misc]
                )
            )
        self._record_health(
            name, status="online", tools_count=len(out), detail=connected_detail(len(out)), is_local=is_local_url(url)
        )
        return out

    def list_specs(self) -> list[ToolSpec]:
        if self.environments is None:
            return []
        now = time.monotonic()
        with self._lock:
            if self._cached_specs and (now - self._cached_at) < self.ttl_s:
                return list(self._cached_specs)
        servers = list(self.environments.servers())
        if not servers:
            with self._lock:
                self._health.clear()
                self._cached_specs = []
                self._cached_at = time.monotonic()
            return []
        specs: list[ToolSpec] = []
        with ThreadPoolExecutor(max_workers=min(6, len(servers))) as pool:
            for batch in pool.map(self._fetch_server_specs, servers):
                specs.extend(batch)
        active_names = {str(getattr(s, "name", "") or "") for s in servers}
        with self._lock:
            for k in list(self._health):
                if k not in active_names:
                    self._health.pop(k, None)
            self._cached_specs = specs
            self._cached_at = time.monotonic()
        return list(specs)
