"""JAgent v8 · MCP 工具适配器（外部适配层）。

MCP（Model Context Protocol）是外部工具提供方。这里把它接成 `ToolRegistry`
里的普通工具：planner 通过 `registry.descriptors()` 看见它，executor 通过
`registry.call()` 调它，HTTP 副作用只发生在**适配层**。内核 / 受信组件
（executor / fold / writer / 终态判定）对它一无所知。

分层约定（重要）：

* 本模块属于**外部适配层**（`jagent/adapters/`），不是 `harness/`——后者是
  确定性内核，架构合规测试禁止它 import `httpx`；
* 发现阶段只产出 `ToolBundle`，由 wiring 装配 `ToolRegistry`；调用只走 `ToolRegistry.call()`，不绕过 Executor；
* 任何失败都收敛成 `ToolResult(ok=False, error_code=...)`，不抛穿到 run。

Fuyao 的响应形状是 `structuredContent = {request_id, code, message, data}`，
`code == 0` 才是业务成功；`data` 才是真正的载荷。
"""

from __future__ import annotations

import json
import logging
import re
import threading
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, cast
from urllib.parse import urlparse

import httpx
import jsonschema

from ..auth import ResolvedAuth, apply_auth
from ..contracts import (
    Idempotency,
    McpServerConfig,
    PostconditionSpec,
    Provenance,
    SideEffect,
    ToolResult,
    ToolSpec,
)

ToolFn = Callable[[dict[str, Any], Any, float], ToolResult]


@dataclass(frozen=True)
class ToolBundle:
    spec: ToolSpec
    fn: ToolFn


logger = logging.getLogger(__name__)


def _parse_json_dict(raw_text: str, *, raw_preview: str) -> dict[str, Any]:
    try:
        parsed = json.loads(raw_text)
    except ValueError as exc:
        raise MCPError(f"Invalid JSON from MCP server: {raw_preview[:300]}") from exc
    if not isinstance(parsed, dict):
        raise MCPError(f"Unexpected MCP JSON payload type ({type(parsed).__name__}): {raw_preview[:300]}")
    return cast(dict[str, Any], parsed)


#: MCP 协议版本（Fuyao 当前接受这个版本）。
PROTOCOL_VERSION = "2025-06-18"


class MCPError(Exception):
    """MCP 调用失败；`error_code` 是 `contracts.ERROR_CLASS` 认得的码。"""

    def __init__(self, message: str, *, error_code: str = "tool_exception") -> None:
        super().__init__(message)
        self.error_code = error_code


@dataclass(frozen=True)
class McpServer:
    """一个 MCP 端点。`name` 只用于给工具加前缀，避免多服务重名。"""

    name: str
    url: str
    api_key: str = ""
    auth_type: str = ""
    headers: tuple[tuple[str, str], ...] = ()
    resolved_auth: ResolvedAuth | None = None


def _is_loopback(url: str) -> bool:
    """URL 的 host 是否指向本机（127.0.0.0/8、localhost、::1）。

    D-083：MCP 端点是部署显式配置的目标，loopback 一律**直连**——Windows 上
    ``httpx(trust_env=True)`` 经 ``urllib.getproxies()`` 回退读注册表系统代理，
    会把本机回环请求送进代理（Clash 等）拿到 502；Linux 上 env 代理变量未配
    ``no_proxy`` 时同样中招。外部端点不受影响，仍然尊重所在平台的代理配置。
    """
    try:
        host = (urlparse(url).hostname or "").lower()
    except ValueError:
        return False
    return host == "localhost" or host.endswith(".localhost") or host == "::1" or host.startswith("127.")


# --------------------------------------------------------------------------- #
# JSON-RPC over HTTP
# --------------------------------------------------------------------------- #
class MCPClient:
    """最小 MCP 客户端：initialize / tools/list / tools/call。"""

    def __init__(
        self,
        url: str,
        api_key: str = "",
        *,
        timeout: float = 60.0,
        auth_type: str = "",
        headers: Mapping[str, str] | Sequence[tuple[str, str]] | None = None,
        resolved_auth: ResolvedAuth | None = None,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self.url = url
        self.api_key = api_key
        self.timeout = timeout
        self.auth_type = auth_type.strip().lower()
        self.extra_headers = {str(k).strip(): str(v).strip() for k, v in (dict(headers).items() if headers else ())}
        self.resolved_auth = resolved_auth
        self._transport = transport
        self._lock = threading.Lock()
        self._http: httpx.Client | None = None
        self.session: str | None = None
        self._id = 0

    def _next_id(self) -> int:
        with self._lock:
            self._id += 1
            return self._id

    def _http_client(self, post_url: str) -> httpx.Client:
        with self._lock:
            if self._http is None:
                self._http = httpx.Client(
                    trust_env=not _is_loopback(post_url),
                    transport=self._transport,
                    limits=httpx.Limits(max_connections=16, max_keepalive_connections=8),
                )
            return self._http

    def close(self) -> None:
        with self._lock:
            http = self._http
            self._http = None
        if http is not None:
            http.close()

    def __enter__(self) -> MCPClient:
        return self

    def __exit__(self, *args: object) -> None:
        self.close()

    def _effective_auth(self) -> ResolvedAuth | None:
        if self.resolved_auth is not None:
            return self.resolved_auth
        if not self.api_key:
            return None
        if self.auth_type == "bearer":
            return ResolvedAuth(scheme="bearer", secret=self.api_key)
        return ResolvedAuth(scheme="header", header_name="X-api-key", secret=self.api_key)

    def _post(self, payload: dict[str, Any], *, timeout: float | None = None) -> dict[str, Any]:  # noqa: C901 - 预存复杂度热点（架构审计 §3 P1-1 God Object），待专项重构；门禁仍拦截新增热点
        headers = {
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
        }
        for k, v in self.extra_headers.items():
            if k and v:
                headers[k] = v
        post_url, headers = apply_auth(self.url, headers, self._effective_auth())
        if self.session:
            headers["Mcp-Session-Id"] = self.session
        try:
            # D-083：loopback 直连，外部端点尊重平台代理配置（env 变量 / 注册表）。
            response = self._http_client(post_url).post(
                post_url,
                json=payload,
                headers=headers,
                timeout=timeout or self.timeout,
            )
        except httpx.TimeoutException as exc:
            raise MCPError(f"timeout: {exc}", error_code="timeout") from exc
        except httpx.TransportError as exc:
            raise MCPError(f"transport: {exc}", error_code="connection_reset") from exc

        session_id = response.headers.get("mcp-session-id")
        if session_id:
            self.session = session_id
        if response.status_code >= 400:
            if response.status_code in (401, 403):
                code = "permission_denied"
            elif response.status_code == 429:
                code = "rate_limited"
            elif response.status_code >= 500:
                code = "upstream_5xx"
            else:
                code = "tool_exception"
            raise MCPError(f"HTTP {response.status_code}: {response.text[:300]}", error_code=code)

        if not response.text.strip():
            return {}
        if "text/event-stream" in response.headers.get("content-type", ""):
            for line in response.text.splitlines():
                if line.startswith("data:"):
                    return _parse_json_dict(line[5:].strip(), raw_preview=response.text)
            raise MCPError(f"SSE response without data: {response.text[:300]}")
        return _parse_json_dict(response.text, raw_preview=response.text)

    def initialize(self, *, timeout: float | None = None) -> dict[str, Any]:
        req_id = self._next_id()
        result = self._post(
            {
                "jsonrpc": "2.0",
                "id": req_id,
                "method": "initialize",
                "params": {
                    "protocolVersion": PROTOCOL_VERSION,
                    "capabilities": {},
                    "clientInfo": {"name": "jagent", "version": "0.2"},
                },
            },
            timeout=timeout,
        )
        self._post({"jsonrpc": "2.0", "method": "notifications/initialized"}, timeout=timeout)
        return result

    def list_tools(self, *, timeout: float | None = None) -> list[dict[str, Any]]:
        req_id = self._next_id()
        result = self._post(
            {"jsonrpc": "2.0", "id": req_id, "method": "tools/list", "params": {}},
            timeout=timeout,
        )
        return list(result.get("result", {}).get("tools", []))

    def call(self, name: str, arguments: Mapping[str, Any], *, timeout: float | None = None) -> dict[str, Any]:
        req_id = self._next_id()
        result = self._post(
            {
                "jsonrpc": "2.0",
                "id": req_id,
                "method": "tools/call",
                "params": {"name": name, "arguments": dict(arguments)},
            },
            timeout=timeout,
        )
        if "error" in result:
            raise MCPError(f"MCP error: {result['error']}")
        return dict(result.get("result", {}))


# --------------------------------------------------------------------------- #
# 结果映射
# --------------------------------------------------------------------------- #
def _first_text(result: Mapping[str, Any]) -> str:
    for block in result.get("content") or []:
        text = str(block.get("text") or "")
        if text:
            return text
    return ""


def extract_mcp_result(result: Mapping[str, Any]) -> tuple[bool, Any, str | None, str]:
    """MCP `tools/call` 结果 → `(ok, data, error_code, error_message)`。"""
    if result.get("isError"):
        return False, None, "tool_exception", _first_text(result) or "MCP tool returned an error"

    structured = result.get("structuredContent")
    if isinstance(structured, dict):
        code = structured.get("code")
        if code is not None and code != 0:
            message = str(structured.get("message") or f"MCP code {code}")
            return False, None, "tool_exception", message
        if "data" in structured:
            return True, structured["data"], None, ""
        # 没有 data 键：把除元信息外的字段当载荷
        return (
            True,
            {k: v for k, v in structured.items() if k not in {"request_id", "code", "message"}},
            None,
            "",
        )

    for block in result.get("content") or []:
        if not isinstance(block, Mapping):
            continue
        text = str(block.get("text") or "")
        if not text:
            continue
        try:
            parsed = json.loads(text)
        except ValueError:
            continue
        if isinstance(parsed, dict):
            code = parsed.get("code")
            if code is not None and code != 0:
                return False, None, "tool_exception", str(parsed.get("message") or f"MCP code {code}")
            if parsed.get("success") is False:
                message = str(parsed.get("message") or parsed.get("error") or "MCP tool reported success=false")
                return False, None, "tool_exception", message
            return True, parsed.get("data", parsed), None, ""
        return True, parsed, None, ""

    return True, dict(result), None, ""


# --------------------------------------------------------------------------- #
# 注册
# --------------------------------------------------------------------------- #
_READ_HINTS = (
    "read",
    "get",
    "list",
    "query",
    "echo",
    "fetch",
    "search",
    "describe",
    "status",
    "geo",
    "regeocode",
    "weather",
    "direction",
    "distance",
    "detail",
    "lookup",
    "info",
    "find",
    "resolve",
    "inspect",
    "route",
    "transit",
    "driving",
    "walking",
    "bicycling",
    "around",
    "ip",
)
_WRITE_HINTS = (
    "write",
    "create",
    "update",
    "delete",
    "remove",
    "set",
    "post",
    "put",
    "send",
    "exec",
    "run",
    "patch",
    "drop",
    "modify",
    "edit",
    "submit",
    "pay",
    "order",
    "cancel",
    "approve",
    "publish",
    "deploy",
)
_ZH_READ_HINTS = (
    "查询",
    "搜索",
    "获取",
    "检索",
    "定位",
    "天气",
    "路径规划",
    "路线规划",
    "距离",
    "周边",
    "详情",
    "地理编码",
    "逆地理",
    "查看",
    "只读",
)
_ZH_WRITE_HINTS = (
    "写入",
    "创建",
    "修改",
    "更新",
    "删除",
    "移除",
    "发送",
    "提交",
    "执行",
    "运行",
    "支付",
    "下单",
    "发布",
    "重置",
)

#: hint 匹配用 alnum 分词精确比对（D-084）：裸子串会把 "offset" 里的 "set"、
#: "budget" 里的 "get" 误命中——现场把只读行情快照判成 IRREVERSIBLE，模型被迫
#: 卡审批；而 \b 词边界又被 snake_case 的下划线破坏（"get_prices" 里 get 后面
#: 是 \w 字符，\bget\b 失配）。alnum 分词两个方向都正确。
_WORDS_RE = re.compile(r"[a-z0-9]+")


def _hint_hit(text: str, hints: tuple[str, ...]) -> bool:
    words = set(_WORDS_RE.findall(text))
    return any(hint in words for hint in hints)


def _zh_hint_hit(text: str, hints: tuple[str, ...]) -> bool:
    return any(hint in text for hint in hints)


def _tool_capability(tool: Mapping[str, Any]) -> tuple[SideEffect, Idempotency, bool]:
    """deny-first：未声明能力的工具按最坏处理，同时兼容标准 MCP annotations 与中英文只读词表。"""
    raw_side = tool.get("sideEffect")
    annotations = tool.get("annotations")
    if isinstance(raw_side, str) and raw_side in {s.value for s in SideEffect}:
        side = SideEffect(raw_side)
    elif isinstance(annotations, Mapping) and annotations.get("destructiveHint") is True:
        side = SideEffect.IRREVERSIBLE
    elif isinstance(annotations, Mapping) and annotations.get("readOnlyHint") is True:
        side = SideEffect.NONE
    else:
        text = f"{tool.get('name') or ''} {tool.get('description') or ''}".lower()
        read_like = _hint_hit(text, _READ_HINTS) or _zh_hint_hit(text, _ZH_READ_HINTS)
        write_like = _hint_hit(text, _WRITE_HINTS) or _zh_hint_hit(text, _ZH_WRITE_HINTS)
        side = SideEffect.NONE if read_like and not write_like else SideEffect.IRREVERSIBLE
    readonly = side is SideEffect.NONE
    idempotency = Idempotency.NATURAL if readonly else Idempotency.NONE
    return side, idempotency, readonly


#: MCP 是外部不可信输入：outputSchema 只做**可选**的 schema_valid 依据，
#: 超过这个体积或本身非法的 schema 一律忽略（不把它变成新的攻击面）。
_MAX_OUTPUT_SCHEMA_CHARS = 200_000


_ENVELOPE_META_KEYS = frozenset({"request_id", "code", "message"})


def _unwrap_envelope_schema(raw: dict[str, Any]) -> dict[str, Any]:
    """与运行期 `_extract` 对齐：若外层是 `{code, request_id, message, data}` 信封，拆出内层 `data` schema。"""
    props = raw.get("properties")
    if not isinstance(props, dict) or "data" not in props or not (set(props) & _ENVELOPE_META_KEYS):
        return raw
    inner = props["data"]
    if not isinstance(inner, dict):
        return raw
    unwrapped = dict(inner)
    for defs_key in ("$defs", "definitions"):
        if defs_key in raw and defs_key not in unwrapped:
            unwrapped[defs_key] = raw[defs_key]
    return unwrapped


def _observations_schema(tool: Mapping[str, Any]) -> dict[str, Any] | None:
    """把 MCP outputSchema 映射成 observations 的 schema（``data`` 键下）。

    MCP 不要求声明 outputSchema；没有就返回 None（= 只能 execution_only）。
    非法/过大的 schema 直接丢弃，不让远端决定我们验证什么。
    """
    raw = tool.get("outputSchema")
    if not isinstance(raw, dict) or not raw:
        return None
    try:
        if len(json.dumps(raw, ensure_ascii=False)) > _MAX_OUTPUT_SCHEMA_CHARS:
            return None
        jsonschema.Draft202012Validator.check_schema(raw)
        payload_schema = _unwrap_envelope_schema(raw)
        jsonschema.Draft202012Validator.check_schema(payload_schema)
    except (TypeError, ValueError, jsonschema.exceptions.SchemaError):
        return None
    return {
        "type": "object",
        "required": ["data"],
        "properties": {"data": payload_schema},
    }


def _build_tool(client: MCPClient, server_name: str, tool: Mapping[str, Any]) -> tuple[ToolSpec, ToolFn]:
    raw_name = str(tool.get("name") or "")
    if not raw_name:
        raise ValueError("MCP tool without a name")
    qualified = f"{server_name}.{raw_name}"
    schema = tool.get("inputSchema")
    if not isinstance(schema, dict) or not schema:
        schema = {"type": "object", "properties": {}}

    side, idempotency, readonly = _tool_capability(tool)
    output_schema = _observations_schema(tool)
    spec = ToolSpec(
        name=qualified,
        version=str(tool.get("version") or "1"),
        args_schema=schema,
        side_effect=side,
        idempotency=idempotency,
        error_codes=(
            "timeout",
            "rate_limited",
            "upstream_5xx",
            "connection_reset",
            "permission_denied",
            "tool_exception",
        ),
        timeout_s=60.0,
        readonly=readonly,
        description=str(tool.get("description") or raw_name),
        # 载荷统一放在 `data` 观测里；它不是合同证据，只是给前端/用户看的原始返回。
        observations=("ok", "data"),
        observation_provenance={"ok": Provenance.SELF_REPORTED, "data": Provenance.DATA},
        # 默认不透明：没有 outputSchema 就没有后置条件，只能 execution_only。
        observations_schema=output_schema,
        postconditions=(PostconditionSpec("schema_valid"),) if output_schema is not None else (),
        opaque=True,
    )

    def run(args: dict[str, Any], workspace: Any, timeout: float) -> ToolResult:
        try:
            base_timeout = timeout or spec.timeout_s
            raw_arg_timeout = args.get("timeout_s")
            if (
                isinstance(raw_arg_timeout, (int, float))
                and not isinstance(raw_arg_timeout, bool)
                and raw_arg_timeout > 0
            ):
                base_timeout = max(base_timeout, min(float(raw_arg_timeout) + 10.0, 180.0))
            result = client.call(raw_name, args, timeout=base_timeout)
        except MCPError as exc:
            return ToolResult(ok=False, error_code=exc.error_code, error_message=str(exc))
        except Exception as exc:  # noqa: BLE001 - 外部服务，失败就是 ToolResult
            return ToolResult(ok=False, error_code="tool_exception", error_message=f"{type(exc).__name__}: {exc}")
        ok, data, error_code, error_message = extract_mcp_result(result)
        if not ok:
            return ToolResult(ok=False, error_code=error_code, error_message=error_message)
        return ToolResult(ok=True, data={"data": data})

    return spec, run


def discover_mcp_tools(
    servers: Sequence[McpServer],
    *,
    tool_allowlist: Sequence[str] | None = None,
    discover_timeout: float = 15.0,
) -> list[ToolBundle]:
    """发现每个 MCP 服务暴露的工具，产出不可变 bundle；不写入 registry。

    发现阶段（initialize / tools/list）是**尽力而为**：任何一个服务连不上就跳过，
    不让 MCP 的可用性拖垮整个应用启动。工具名形如 `meta.get_meta_tickers_search`。
    """
    bundles: list[ToolBundle] = []
    allow = set(tool_allowlist) if tool_allowlist is not None else None
    for server in servers:
        client: MCPClient | None = None
        try:
            client = MCPClient(
                server.url,
                server.api_key,
                auth_type=server.auth_type,
                headers=server.headers,
                resolved_auth=server.resolved_auth,
            )
            client.initialize(timeout=discover_timeout)
            tools = client.list_tools(timeout=discover_timeout)
        except Exception as exc:  # noqa: BLE001 - 发现失败不阻断启动
            if client is not None:
                client.close()
            logger.warning("MCP server %s discover failed: %r", server.name, exc)
            continue
        added = 0
        for tool in tools:
            raw = str(tool.get("name") or "")
            if not raw:
                continue
            if allow is not None and raw not in allow:
                continue
            try:
                spec, fn = _build_tool(client, server.name, tool)
            except Exception as exc:  # noqa: BLE001
                logger.warning("MCP tool %s build failed: %r", raw, exc)
                continue
            cast(Any, fn)._mcp_client = client  # noqa: SLF001
            bundles.append(ToolBundle(spec, fn))
            added += 1
        if added == 0:
            client.close()
    return bundles


def mcp_servers_from_config(configs: Sequence[McpServerConfig], env: Mapping[str, str]) -> list[McpServer]:
    """配置清单 + 环境凭证 → 运行期服务列表（D-082）。

    清单来自 ``config/mcp.toml``（``jagent.config.load_mcp_servers``）；key 只认
    环境变量 ``JAGENT_MCP_API_KEY``。清单非空但缺 key 时**警告并整体关闭**——
    凭证缺席是部署状态不是配置损坏（与 ``agent.model.from_env`` 的降级同族），
    启动日志如实显示 ``mcp=off``。
    """
    if not configs:
        return []
    key = str(env.get("JAGENT_MCP_API_KEY") or "").strip()
    if not key:
        logger.warning(
            "MCP 服务清单非空（%d 个服务）但未设置 JAGENT_MCP_API_KEY，MCP 整体关闭",
            len(configs),
        )
        return []
    return [McpServer(config.name, config.url, key) for config in configs]


__all__ = [
    "MCPClient",
    "MCPError",
    "McpServer",
    "extract_mcp_result",
    "mcp_servers_from_config",
    "discover_mcp_tools",
]
