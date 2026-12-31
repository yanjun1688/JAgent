"""网络地址判定底座（唯一真相：不依赖 copilot/路由层，供底座与上层共同复用）。"""

from __future__ import annotations

from urllib.parse import urlparse


def is_local_url(url: str) -> bool:
    """唯一本机判定实现：仅 127.0.0.1 / localhost / ::1 视为本机服务（供日志分级与启动白名单复用）。"""
    host = (urlparse(url).hostname or "").lower()
    return host in ("127.0.0.1", "localhost", "::1")
