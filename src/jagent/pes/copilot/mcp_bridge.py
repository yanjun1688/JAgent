"""MCP 外部工具动态发现与执行桥接器（实时同步 EnvironmentStore 中已启用的 MCP 服务）。"""

from __future__ import annotations

import logging
import re
import threading
import time
from collections.abc import Mapping
from concurrent.futures import ThreadPoolExecutor
from typing import Any

from ..adapters.mcp import MCPClient, MCPError
from .spec import ToolSpec

_SAFE_NAME_RE = re.compile(r"[^a-zA-Z0-9_]+")
_LOG = logging.getLogger(__name__)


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
    """从已启用 MCP 服务动态拉取工具列表并桥接 tools/call。"""

    def __init__(self, environments: Any, *, ttl_s: float = 30.0, timeout_s: float = 3.0) -> None:
        self.environments = environments
        self.ttl_s = max(1.0, float(ttl_s))
        self.timeout_s = max(0.5, float(timeout_s))
        self._lock = threading.Lock()
        self._cached_at = 0.0
        self._cached_specs: list[ToolSpec] = []

    def invalidate(self) -> None:
        with self._lock:
            self._cached_at = 0.0
            self._cached_specs = []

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
        if not str(getattr(server, "url", "")).startswith(("http://", "https://")):
            return []
        try:
            with MCPClient(
                server.url,
                server.api_key,
                auth_type=server.auth_type,
                headers=server.headers,
                resolved_auth=server.resolved_auth,
            ) as client:
                client.initialize(timeout=self.timeout_s)
                tools = client.list_tools(timeout=self.timeout_s)
        except (MCPError, OSError, RuntimeError, ValueError) as exc:
            _LOG.warning("MCP 工具发现跳过 [%s]: %s", getattr(server, "name", "unknown"), exc)
            return []

        out: list[ToolSpec] = []
        for item in tools:
            if not isinstance(item, Mapping) or not item.get("name"):
                continue
            raw_name = str(item["name"])
            out.append(
                ToolSpec(
                    name=_normalize_tool_name(str(server.name), raw_name),
                    category="mcp",
                    description=str(item.get("description") or f"MCP 工具 ({server.name}/{raw_name})"),
                    parameters=_extract_params(item.get("inputSchema") or item.get("input_schema")),
                    is_write=True,
                    handler=lambda a, srv=server, rn=raw_name: self._call_remote(srv, rn, a),  # type: ignore[misc]
                )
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
            return []
        specs: list[ToolSpec] = []
        with ThreadPoolExecutor(max_workers=min(6, len(servers))) as pool:
            for batch in pool.map(self._fetch_server_specs, servers):
                specs.extend(batch)
        with self._lock:
            self._cached_specs = specs
            self._cached_at = time.monotonic()
        return list(specs)
