"""M2 装配与切换：http 工具进注册表、激活绑定触发 refresh、FakeTransport 全程离线。

生效语义（I7）：绑定变更由显式管理动作（激活 API）触发 rebuild——下一次
工具调用即用新绑定；未绑定时工具调用如实报 env_not_bound，不碰网络。
"""

from __future__ import annotations

from pathlib import Path

import httpx
from starlette.testclient import TestClient

from jagent.api import create_app
from jagent.contracts import SideEffect
from jagent.environments import AuthSpec, EnvRecord, save_environment
from jagent.wiring import BuildOptions, build_app


def _echo_handler(request: httpx.Request) -> httpx.Response:
    return httpx.Response(200, json={"auth_seen": request.headers.get("authorization", "")})


def _demo_record(env_id: str = "demo") -> EnvRecord:
    return EnvRecord(
        env_id=env_id,
        name="演示环境",
        base_url="https://demo.example.com",
        auth=AuthSpec(type="bearer", value="tok-123"),
    )


def test_http_tools_registered_even_without_environment(tmp_path: Path) -> None:
    """Given 全新数据根（无激活环境），When 装配，Then http 双工具在注册表里
    且声明诚实；调用如实报 env_not_bound（不碰网络）。"""
    app = build_app(tmp_path)
    try:
        assert "http.read" in app.registry.names()
        assert "http.write" in app.registry.names()
        assert app.registry.get("http.write").side_effect is SideEffect.IRREVERSIBLE
        result = app.registry.call(
            "http.read", {"method": "GET", "path": "/x"}, workspace=tmp_path / "ws"
        )
        assert not result.ok and result.error_code == "env_not_bound"
    finally:
        app.close()


def test_activate_api_rebinds_environment_and_tool_uses_it(tmp_path: Path) -> None:
    """Given MockTransport 装配 + API 激活环境，When 之后调用 http.read，
    Then 请求打到新绑定目标的 base_url 且凭据注入——重建注册表 + 重绑栈生效。"""
    save_environment(tmp_path, _demo_record())
    app = build_app(tmp_path, options=BuildOptions(http_transport=httpx.MockTransport(_echo_handler)))
    try:
        api = create_app(root=tmp_path, app=app)
        with TestClient(api) as client:
            response = client.post("/api/environments/demo/activate")
            assert response.status_code == 200
        result = app.registry.call(
            "http.read", {"method": "GET", "path": "/ping"}, workspace=tmp_path / "ws"
        )
        assert result.ok
        assert result.data["url"] == "https://demo.example.com/ping"
        assert result.data["request_headers"]["authorization"] == "<redacted>"
    finally:
        app.close()


def test_deactivate_clears_binding_and_tools_report_it(tmp_path: Path) -> None:
    """Given 已激活环境，When API 取消绑定，When 再调用，
    Then 如实报 env_not_bound——取消绑定是一个诚实状态，不是残留旧绑定。"""
    save_environment(tmp_path, _demo_record())
    app = build_app(tmp_path, options=BuildOptions(http_transport=httpx.MockTransport(_echo_handler)))
    try:
        api = create_app(root=tmp_path, app=app)
        with TestClient(api) as client:
            assert client.post("/api/environments/demo/activate").status_code == 200
            assert client.post("/api/environments/deactivate").status_code == 200
        result = app.registry.call(
            "http.read", {"method": "GET", "path": "/ping"}, workspace=tmp_path / "ws"
        )
        assert not result.ok and result.error_code == "env_not_bound"
    finally:
        app.close()
