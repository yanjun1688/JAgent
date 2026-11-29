"""JAgent v8 · HTTP 工具传输层（M2，W1）：对被测环境发真实请求并结构化留痕。

落点 = adapters/（conformance：harness 零网络依赖，httpx 与 mcp.py 同族）；
工具仍是装配期内建族——bundles 进 build_tool_registry（D-079 边界不变，无运行时可变）。

两个内建工具，声明诚实（registry.py:649 纪律）——一个 ToolSpec 只能声明一个
side_effect（contracts.py:557 静态形状），方法白名单在各自 args 校验层拒绝：

* ``http.read``：GET/HEAD/OPTIONS，``SideEffect.NONE``（免批）；
* ``http.write``：POST/PUT/DELETE/PATCH，``SideEffect.IRREVERSIBLE``（gated，
  PRD 铁律 1"写操作必确认"由现有审批机制直接承载）。

行为细则（模块规格 M2 §4）：

* **凭据注入在工具层**：base_url/鉴权来自绑定的
  :class:`~jagent.environments.ResolvedEnvironment`；模型同名头被注入凭据
  **强制覆盖**——模型永不提供凭据（构造保证）。
* **重定向不自动跟随**：3xx 是观测（status + Location），跨域重定向泄凭据
  这一类问题在构造上不存在。
* **脱敏在工具边界、进真相之前**：响应头走
  :func:`jagent.logsupport.redact_headers`（凭证类整值替换），体走
  :func:`jagent.logsupport.redact_personal`（PII 白名单）。事件是 append-only
  （I1）——PII 进观测就是真相源，事后无法撤回。
* **响应体封顶**：``Budget.http_body_max_chars``（I6 旋钮），超限如实标记。
* **错误码族**：``invalid_args / env_not_bound / timeout / connection_reset /
  tool_exception``——HTTP 状态码（401/403/429/5xx）是**观测不是错误**：
  被测系统返回什么就是什么（比 mcp.py 的语义映射更直接的诚实边界）。
* **方法分类是启发式不是保证**：GET /logout 类现实存在，兜底是审批闸门本身
  与 per-env 数据旋钮（待真实事故再议）。

传输底座是 httpx；测试经 ``transport`` 注入 ``httpx.MockTransport``（FakeTransport
注入点，装配期依赖注入，I2 无涉——本模块不含模型）。代理策略沿用 D-083：
部署显式配置的目标，loopback 直连、外部端点尊重环境代理。
"""

from __future__ import annotations

import contextlib
import ipaddress
import json
import time
from typing import Any
from urllib.parse import urlsplit

import httpx

from ..contracts import (
    Budget,
    Idempotency,
    PostconditionSpec,
    Provenance,
    RedactRules,
    SideEffect,
    ToolResult,
    ToolSpec,
)
from ..environments import ResolvedEnvironment
from ..harness.registry import ToolBundle, ToolFn
from ..logsupport import redact_headers, redact_personal

#: 读方法白名单（``http.read``）。
READ_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})
#: 写方法白名单（``http.write``）。
WRITE_METHODS = frozenset({"POST", "PUT", "DELETE", "PATCH"})

_HTTP_ARGS_SCHEMA = {
    "type": "object",
    "properties": {
        "method": {"type": "string", "description": "HTTP method (allowed set depends on the tool)"},
        "path": {
            "type": "string",
            "description": "path relative to the environment base_url, must start with '/'; "
            "absolute URLs are rejected (no escape from the target)",
        },
        "query": {"type": "object", "description": "query parameters as key/value pairs"},
        "headers": {
            "type": "object",
            "description": "business headers; injected credentials always win on name conflicts",
        },
        "body": {"type": "string", "description": "request body (http.write only)"},
    },
    "required": ["method", "path"],
}


def http_tool_bundles(
    resolved: ResolvedEnvironment | None,
    budget: Budget,
    redact_rules: RedactRules,
    *,
    transport: httpx.BaseTransport | None = None,
) -> list[ToolBundle]:
    """http.read / http.write 的不可变注册数据。

    ``resolved`` 在装配期解析一次（I7：绑定变更 = 重建注册表，无热切换）；
    ``transport`` 是测试/FakeTransport 注入点；``redact_rules`` 是 PII 白名单
    （config/redact.toml，进真相之前应用）。
    """
    return [
        ToolBundle(_HTTP_READ_SPEC, _http_fn(READ_METHODS, resolved, budget, redact_rules, transport)),
        ToolBundle(_HTTP_WRITE_SPEC, _http_fn(WRITE_METHODS, resolved, budget, redact_rules, transport)),
    ]


_HTTP_READ_SPEC = ToolSpec(
    name="http.read",
    version="1",
    args_schema=_HTTP_ARGS_SCHEMA,
    side_effect=SideEffect.NONE,
    idempotency=Idempotency.NATURAL,
    error_codes=("invalid_args", "env_not_bound", "timeout", "connection_reset", "tool_exception"),
    timeout_s=30.0,
    readonly=True,
    description=(
        "Send a read-only HTTP request (GET/HEAD/OPTIONS) to the currently bound environment. "
        "base_url and credentials come from the environment binding; the model only writes a "
        "relative path plus business parameters. HTTP status codes are observations, not errors. "
        "Redirects are observed (status + Location), never auto-followed. Bodies are redacted "
        "(credentials + PII) before entering the event log or artifacts."
    ),
    observations=("ok", "status", "body"),
    observation_provenance={"ok": Provenance.SELF_REPORTED, "status": Provenance.PROCESS, "body": Provenance.DATA},
    postconditions=(PostconditionSpec("observation_present", {"name": "status"}),),
)

_HTTP_WRITE_SPEC = ToolSpec(
    name="http.write",
    version="1",
    args_schema=_HTTP_ARGS_SCHEMA,
    side_effect=SideEffect.IRREVERSIBLE,
    # 写请求不承诺幂等：要不要 gated 是计划侧的事，声明必须诚实（registry.py:649 纪律）。
    idempotency=Idempotency.NONE,
    error_codes=("invalid_args", "env_not_bound", "timeout", "connection_reset", "tool_exception"),
    timeout_s=60.0,
    readonly=False,
    description=(
        "Send a state-changing HTTP request (POST/PUT/DELETE/PATCH) to the currently bound "
        "environment. Irreversible: always gated, so a human approves the exact write before it "
        "happens (PRD rule 1). Same credential/redirect/redaction semantics as http.read; "
        "method-based classification is a heuristic, not a guarantee — the approval gate is the "
        "real boundary."
    ),
    observations=("ok", "status", "body"),
    observation_provenance={"ok": Provenance.SELF_REPORTED, "status": Provenance.PROCESS, "body": Provenance.DATA},
    postconditions=(PostconditionSpec("observation_present", {"name": "status"}),),
)


def _http_fn(
    allowed_methods: frozenset[str],
    resolved: ResolvedEnvironment | None,
    budget: Budget,
    redact_rules: RedactRules,
    transport: httpx.BaseTransport | None,
) -> ToolFn:
    """构造一个工具函数：闭包持有装配期解析的环境与脱敏规则（无会话态）。"""

    def run(args: dict[str, Any], workspace: Any, timeout: float) -> ToolResult:
        invalid = _validate_args(args, allowed_methods)
        if invalid is not None:
            return invalid
        if resolved is None:
            return ToolResult(
                ok=False,
                error_code="env_not_bound",
                error_message="没有激活的被测环境：先创建环境并激活后重试。",
            )
        method = str(args["method"]).upper()
        path = str(args["path"])
        body = args.get("body")
        request_headers = {
            **{str(key): str(value) for key, value in (args.get("headers") or {}).items()},
            **resolved.headers,
        }
        body = args.get("body")
        if body is not None and not any(key.lower() == "content-type" for key in request_headers):
            # 确定性默认：JSON 形状的体按 JSON 声明，其余按 UTF-8 文本——
            # 被测系统收到什么在观测里可复现，不靠 httpx 的沉默行为。
            guess = "application/json" if body.lstrip()[:1] in ("{", "[") else "text/plain; charset=utf-8"
            request_headers = {**request_headers, "content-type": guess}
        client = _client_for(resolved, transport)
        request = client.build_request(
            method,
            resolved.base_url.rstrip("/") + path,
            params=args.get("query") or None,
            headers=request_headers,
            content=body,
        )
        started = time.perf_counter()
        response: httpx.Response | None = None
        try:
            response = client.send(request, stream=True)
            raw_body, truncated = _read_body(response, max(1, int(budget.http_body_max_chars)))
        except httpx.TimeoutException as exc:
            return ToolResult(ok=False, error_code="timeout", error_message=f"请求超时：{exc}")
        except httpx.TransportError as exc:
            return ToolResult(ok=False, error_code="connection_reset", error_message=f"连不上被测系统：{exc}")
        except Exception as exc:  # noqa: BLE001 - 工具异常收编为一条可记录的失败（executor 同纪律）
            return ToolResult(ok=False, error_code="tool_exception", error_message=f"{type(exc).__name__}: {exc}")
        finally:
            # 响应先关（流可能还挂着连接）、客户端后关；失败路径也必须收干净。
            if response is not None:
                with contextlib.suppress(Exception):
                    response.close()
            client.close()
        elapsed_ms = int((time.perf_counter() - started) * 1000)

        data: dict[str, Any] = {
            "status": response.status_code,
            "url": str(request.url),
            "env_id": resolved.env_id,
            "method": method,
            "path": path,
            "request_headers": redact_headers(dict(request.headers)),
            "response_headers": redact_headers(dict(response.headers)),
            "body": _redact_body(raw_body, redact_rules),
            "body_truncated": truncated,
            "elapsed_ms": elapsed_ms,
        }
        if body is not None:
            data["request_body"] = redact_personal(str(body), redact_rules)
        return ToolResult(ok=True, data=data)

    return run


def _validate_args(args: dict[str, Any], allowed_methods: frozenset[str]) -> ToolResult | None:
    """args 校验：方法白名单 / 相对路径 / 类型形状；违规返回 invalid_args 结果。"""
    method = str(args.get("method", "")).upper()
    if method not in allowed_methods:
        allowed = "/".join(sorted(allowed_methods))
        return ToolResult(
            ok=False,
            error_code="invalid_args",
            error_message=f"这个工具只允许 {allowed}，收到 {method or '空方法'}。",
        )
    path = args.get("path")
    if not isinstance(path, str) or not path.startswith("/") or path.startswith("//") or "://" in path:
        return ToolResult(
            ok=False,
            error_code="invalid_args",
            error_message="path 必须是以 / 开头的相对路径（不允许绝对 URL 逃逸出被测目标）。",
        )
    body = args.get("body")
    if body is not None:
        if allowed_methods is READ_METHODS:
            return ToolResult(ok=False, error_code="invalid_args", error_message="http.read 不接受请求体。")
        if not isinstance(body, str):
            return ToolResult(ok=False, error_code="invalid_args", error_message="body 必须是字符串。")
    for key in ("query", "headers"):
        value = args.get(key)
        if value is not None and not isinstance(value, dict):
            return ToolResult(ok=False, error_code="invalid_args", error_message=f"{key} 必须是键值对象。")
    return None


def _client_for(resolved: ResolvedEnvironment, transport: httpx.BaseTransport | None) -> httpx.Client:
    """按绑定环境构造一次性的 httpx 客户端（QA 请求量级，无连接池负担）。

    TLS 豁免只影响本环境的连接；代理策略沿用 D-083（loopback 直连、外部端点
    尊重环境代理）；重定向一律不自动跟随。
    """
    options: dict[str, Any] = {
        "verify": not resolved.tls_allow_self_signed,
        "trust_env": not _is_loopback_url(resolved.base_url),
        "follow_redirects": False,
    }
    if transport is not None:
        return httpx.Client(transport=transport, **options)
    return httpx.Client(**options)


def _read_body(response: httpx.Response, cap: int) -> tuple[str, bool]:
    """流式读体并封顶：读到 cap 为止，超限如实标记（不吞也不爆）。"""
    chunks: list[bytes] = []
    total = 0
    truncated = False
    for chunk in response.iter_bytes():
        if total >= cap:
            truncated = True
            break
        take = chunk[: cap - total]
        chunks.append(take)
        total += len(take)
        if len(chunk) > len(take):
            truncated = True
            break
    charset = response.encoding or "utf-8"
    try:
        return bytes(b"".join(chunks)).decode(charset, errors="replace"), truncated
    except LookupError:  # 未知 charset：按 utf-8 兜底，不冒充工具失败
        return bytes(b"".join(chunks)).decode("utf-8", errors="replace"), truncated


def _redact_body(text: str, rules: RedactRules) -> str:
    """体脱敏：JSON 可解析则按结构走字段名规则 + 模式；否则整串模式替换。"""
    stripped = text.lstrip()
    if stripped[:1] in ("{", "["):
        try:
            parsed = json.loads(text)
        except ValueError:
            parsed = None
        if isinstance(parsed, (dict, list)):
            return json.dumps(redact_personal(parsed, rules), ensure_ascii=False)
    return str(redact_personal(text, rules))


def _is_loopback_url(url: str) -> bool:
    """loopback 判定（D-083 同族）：部署显式配置的目标，loopback 直连不走系统代理。"""
    try:
        host = urlsplit(url).hostname or ""
    except ValueError:
        return False
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


#: 供装配方核对 http 工具名（MCP 外部工具重名时按既有策略跳过并告警）。
HTTP_TOOL_NAMES: tuple[str, ...] = (_HTTP_READ_SPEC.name, _HTTP_WRITE_SPEC.name)
