"""HTTP 遥测与契约探测适配器。"""

from __future__ import annotations

import time
from collections.abc import Mapping, Sequence
from typing import Any

import httpx


def diff_openapi_operations(
    baseline: Sequence[Mapping[str, Any]],
    live: Sequence[Mapping[str, Any]],
) -> dict[str, Any]:
    """对比基线契约与线上 OpenAPI 操作集合，检测增删漂移。"""
    base_set = {f"{str(op.get('method', '')).upper()} {op.get('path', '')}" for op in baseline}
    live_set = {f"{str(op.get('method', '')).upper()} {op.get('path', '')}" for op in live}
    added = sorted(live_set - base_set)
    removed = sorted(base_set - live_set)
    return {
        "has_drift": bool(added or removed),
        "baseline_count": len(base_set),
        "live_count": len(live_set),
        "added": added,
        "removed": removed,
    }


class HttpTelemetryAdapter:
    """基于 httpx 的轻量 HTTP 探活与 OpenAPI Schema 拉取适配器。"""

    def probe_http(self, url: str, *, timeout_s: float = 5.0) -> dict[str, Any]:
        cleaned = url.strip()
        if not cleaned:
            return {"url": "", "ok": False, "status_code": 0, "latency_ms": 0, "body_preview": "empty url"}
        t0 = time.monotonic()
        try:
            with httpx.Client(timeout=timeout_s) as client:
                resp = client.get(cleaned)
            latency_ms = int((time.monotonic() - t0) * 1000)
            return {
                "url": cleaned,
                "ok": 200 <= resp.status_code < 400,
                "status_code": resp.status_code,
                "latency_ms": latency_ms,
                "body_preview": resp.text[:400],
            }
        except httpx.HTTPError as exc:
            latency_ms = int((time.monotonic() - t0) * 1000)
            return {
                "url": cleaned,
                "ok": False,
                "status_code": 0,
                "latency_ms": latency_ms,
                "body_preview": str(exc)[:400],
            }

    def fetch_schema(self, url: str, *, timeout_s: float = 10.0) -> str:
        cleaned = url.strip()
        if not cleaned.startswith(("http://", "https://")):
            raise ValueError("openapi_url 必须以 http:// 或 https:// 开头")
        with httpx.Client(timeout=timeout_s) as client:
            resp = client.get(cleaned)
            resp.raise_for_status()
            return resp.text
