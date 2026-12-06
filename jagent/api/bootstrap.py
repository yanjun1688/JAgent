"""JAgent v8 · HTTP 入口的装配（组合根的一部分）。

把 build_app 的装配从 `api/app.py` 搬出来：`app.py` 只做路由注册，
本模块只做装配，职责不混在一起。

依赖方向：`api/bootstrap.py` → `wiring`（唯一装配处）。这是 HTTP 这条入口
自己需要的装配 seam，其余 L7 模块不碰 wiring。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Sequence

from ..adapters.mcp import McpServer
from ..wiring import App, BuildOptions, build_app


def build_app_for_http(
    root: str | Path,
    *,
    model: Any = None,
    mcp_servers: Sequence[McpServer] | None = None,
) -> App:
    """给 HTTP 入口装配一个 App。

    HTTP 入口是"个人工作台"，装配 test.run（复合测试工具）；其余入口/测试默认不装，
    保持默认工具目录不变（工具目录会改变规划期的模型调用次数）。
    """
    return build_app(
        Path(root),
        options=BuildOptions(model=model, mcp_servers=mcp_servers, include_test_tool=True),
    )
