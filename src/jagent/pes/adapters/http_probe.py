"""只读 HTTP 探活与鉴权核验工具（`http.probe`）。

职责：
1. 在编写接口测试前，对目标 URL 做只读 `GET`/`HEAD` 探活与鉴权校验；
2. 复用共享凭据库 `CredentialStore` + `apply_auth` 安全注入鉴权头或 Query 参数；
3. 对响应正文与错误信息执行密钥脱敏，避免凭据经观测窗口外泄。
"""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any

import httpx

from ..auth import CredentialStore, apply_auth
from ..contracts import (
    Idempotency,
    Provenance,
    SideEffect,
    ToolResult,
    ToolSpec,
)
from ..harness.registry import ToolBundle
from .mcp import _is_loopback

HTTP_PROBE_TOOL = "http.probe"
_ALLOWED_METHODS = frozenset({"GET", "HEAD"})

HTTP_PROBE_ARGS_SCHEMA: dict[str, Any] = {
    "type": "object",
    "required": ["url"],
    "properties": {
        "url": {"type": "string", "description": "目标 http(s):// URL"},
        "method": {"type": "string", "description": "只读 HTTP 方法，仅支持 GET（默认）或 HEAD"},
        "credential_id": {"type": "string", "description": "可选共享凭据 ID（自动注入鉴权并脱敏）"},
        "headers": {"type": "object", "description": "可选附加请求头"},
        "timeout_s": {"type": "number", "description": "可选超时秒数（默认 10，范围 1..30）"},
    },
}

HTTP_PROBE_SPEC = ToolSpec(
    name=HTTP_PROBE_TOOL,
    version="1",
    args_schema=HTTP_PROBE_ARGS_SCHEMA,
    side_effect=SideEffect.NONE,
    idempotency=Idempotency.NATURAL,
    error_codes=("invalid_args", "not_found"),
    timeout_s=35.0,
    readonly=True,
    description=(
        "Send a read-only GET or HEAD probe to an HTTP(S) endpoint with optional shared credential "
        "injection to verify reachability and authentication status."
    ),
    observations=("ok", "reachable", "status_code", "ok_2xx", "latency_ms", "content_type", "body_excerpt", "error"),
    observation_provenance={
        "ok": Provenance.SELF_REPORTED,
        "reachable": Provenance.DATA,
        "status_code": Provenance.DATA,
        "ok_2xx": Provenance.DATA,
        "latency_ms": Provenance.DATA,
        "content_type": Provenance.DATA,
        "body_excerpt": Provenance.DATA,
        "error": Provenance.DATA,
    },
)


def _redact(text: str, secret: str) -> str:
    if not secret or not text:
        return text
    return text.replace(secret, "***")


def _execute_probe(credentials: CredentialStore, args: dict[str, Any], timeout: float) -> ToolResult:
    url = str(args.get("url") or "").strip()
    if not url.startswith(("http://", "https://")):
        return ToolResult(ok=False, error_code="invalid_args", error_message="url 必须是 http(s):// 开头")

    method = str(args.get("method") or "GET").strip().upper()
    if method not in _ALLOWED_METHODS:
        return ToolResult(ok=False, error_code="invalid_args", error_message="http.probe 仅允许只读 GET 或 HEAD")

    raw_headers = args.get("headers")
    headers: dict[str, str] = {}
    if raw_headers is not None:
        if not isinstance(raw_headers, dict):
            return ToolResult(ok=False, error_code="invalid_args", error_message="headers 必须是对象")
        headers = {str(k).strip(): str(v).strip() for k, v in raw_headers.items() if str(k).strip()}

    credential_id = str(args.get("credential_id") or "").strip()
    auth = None
    secret = ""
    if credential_id:
        auth = credentials.resolve(credential_id)
        if auth is None:
            return ToolResult(ok=False, error_code="not_found", error_message=f"未找到共享凭据：{credential_id}")
        secret = auth.secret

    raw_timeout = args.get("timeout_s", 10.0)
    req_timeout = max(1.0, min(30.0, float(raw_timeout) if isinstance(raw_timeout, (int, float)) else 10.0))
    if timeout > 0:
        req_timeout = min(req_timeout, float(timeout))

    final_url, final_headers = apply_auth(url, headers, auth)
    t0 = time.monotonic()
    try:
        resp = httpx.request(
            method,
            final_url,
            headers=final_headers,
            timeout=req_timeout,
            follow_redirects=True,
            trust_env=not _is_loopback(final_url),
        )
        elapsed_ms = int((time.monotonic() - t0) * 1000)
        excerpt = "" if method == "HEAD" else _redact(resp.text[:1000], secret)
        return ToolResult(
            ok=True,
            data={
                "reachable": True,
                "status_code": resp.status_code,
                "ok_2xx": 200 <= resp.status_code < 300,
                "latency_ms": elapsed_ms,
                "content_type": resp.headers.get("content-type", ""),
                "body_excerpt": excerpt,
                "error": "",
            },
        )
    except Exception as exc:  # noqa: BLE001
        elapsed_ms = int((time.monotonic() - t0) * 1000)
        err_msg = _redact(str(exc) or exc.__class__.__name__, secret)
        return ToolResult(
            ok=True,
            data={
                "reachable": False,
                "status_code": 0,
                "ok_2xx": False,
                "latency_ms": elapsed_ms,
                "content_type": "",
                "body_excerpt": "",
                "error": err_msg,
            },
        )


def build_http_probe_bundle(credentials: CredentialStore) -> ToolBundle:
    """构造 `http.probe` 工具包。"""

    def _run(args: dict[str, Any], _workspace: Path, timeout: float) -> ToolResult:
        return _execute_probe(credentials, args, timeout)

    return ToolBundle(HTTP_PROBE_SPEC, _run)
