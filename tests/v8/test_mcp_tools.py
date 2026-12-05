"""MCP 适配器回归测试（不联网）。

用 monkeypatch 替换 `httpx.post`，验证：
* `tools/list` 发现 → 注册进 ToolRegistry，名字带服务前缀；
* `tools/call` 成功 → `ToolResult.data["data"]` 是载荷；
* 业务码非 0 / isError / HTTP 4xx → 收敛成 ToolResult，不抛穿；
* `mcp_servers_from_config` 的 key 识别与缺 key 降级（D-082：清单在 config/mcp.toml）；
* loopback 端点直连、外部端点尊重平台代理配置（D-083）。
"""

from __future__ import annotations

import logging
from typing import Any

import httpx
import pytest

from jagent.adapters.mcp import (
    MCPClient,
    McpServer,
    _build_tool,
    _is_loopback,
    discover_mcp_tools,
    mcp_servers_from_config,
)
from jagent.contracts import McpServerConfig, Plan, Provenance, Step
from jagent.harness.plancheck import check_plan
from jagent.harness.registry import ToolRegistry

TOOL = {
    "name": "echo",
    "description": "echo back",
    "inputSchema": {
        "type": "object",
        "properties": {"q": {"type": "string"}},
        "required": ["q"],
    },
}


def _ok(data):
    return httpx.Response(200, json={"jsonrpc": "2.0", "id": 3, "result": data})


def _make_post(*, business_code=0, is_error=False, status=200):
    def fake_post(url, json=None, headers=None, timeout=None, **kwargs):
        payload = json or {}
        method = payload.get("method")
        if method == "initialize":
            return httpx.Response(
                200,
                json={
                    "jsonrpc": "2.0",
                    "id": 1,
                    "result": {"protocolVersion": "2025-06-18", "capabilities": {}},
                },
            )
        if method == "notifications/initialized":
            return httpx.Response(202)
        if method == "tools/list":
            return httpx.Response(200, json={"jsonrpc": "2.0", "id": 2, "result": {"tools": [TOOL]}})
        if method == "tools/call":
            if status >= 400:
                return httpx.Response(status, text="denied")
            args = (payload.get("params") or {}).get("arguments") or {}
            result = {
                "isError": is_error,
                "structuredContent": {
                    "code": business_code,
                    "message": "success" if business_code == 0 else "boom",
                    "data": {"echo": args.get("q")} if business_code == 0 else None,
                },
            }
            return _ok(result)
        return httpx.Response(200, json={"jsonrpc": "2.0", "id": 0, "result": {}})

    return fake_post


def _register(monkeypatch, **kwargs) -> tuple[ToolRegistry, list[str]]:
    monkeypatch.setattr("jagent.adapters.mcp.httpx.post", _make_post(**kwargs))
    bundles = discover_mcp_tools([McpServer("fake", "http://fake", "k")])
    return ToolRegistry(bundles), [bundle.spec.name for bundle in bundles]


def test_discovery_registers_prefixed_tool(monkeypatch):
    registry, registered = _register(monkeypatch)
    assert registered == ["fake.echo"]
    spec = registry.get("fake.echo")
    assert spec.readonly is True
    assert spec.side_effect.value == "none"
    assert spec.observations == ("ok", "data")
    assert spec.args_schema["required"] == ["q"]


def test_mcp_tool_is_opaque_and_execution_only_by_default() -> None:
    """D-062：MCP 不要求声明 schema/postconditions；默认不透明、没有合同。"""
    spec, _fn = _build_tool(object(), "fake", TOOL)

    assert spec.opaque is True
    assert spec.postconditions == ()
    assert spec.observations_schema is None
    assert spec.observation_provenance == {
        "ok": Provenance.SELF_REPORTED,
        "data": Provenance.DATA,
    }
    # 没有合同：计划只能省略 verify（execution_only）。
    assert check_plan(Plan(steps=(Step(id="s1", tool="fake.echo", args={"q": "hi"}),)), {"fake.echo": spec}) == []


def test_output_schema_enables_optional_schema_valid() -> None:
    tool = {
        **TOOL,
        "outputSchema": {
            "type": "object",
            "properties": {"echo": {"type": "string"}},
            "required": ["echo"],
        },
    }
    spec, _fn = _build_tool(object(), "fake", tool)

    assert spec.opaque is True
    assert spec.observations_schema is not None
    assert [item.id for item in spec.postconditions] == ["schema_valid"]


def test_invalid_output_schema_is_ignored_not_a_new_attack_surface() -> None:
    tool = {**TOOL, "outputSchema": {"type": "not-a-json-type"}}
    spec, _fn = _build_tool(object(), "fake", tool)

    assert spec.observations_schema is None
    assert spec.postconditions == ()


def test_successful_call_returns_payload_under_data(monkeypatch):
    registry, _ = _register(monkeypatch)
    result = registry.call("fake.echo", {"q": "hi"}, workspace=".", timeout=5)
    assert result.ok is True
    assert result.data == {"data": {"echo": "hi"}}


def test_business_error_becomes_tool_result(monkeypatch):
    registry, _ = _register(monkeypatch, business_code=2003)
    result = registry.call("fake.echo", {"q": "hi"}, workspace=".", timeout=5)
    assert result.ok is False
    assert result.error_code == "tool_exception"
    assert "boom" in result.error_message


def test_is_error_becomes_tool_result(monkeypatch):
    registry, _ = _register(monkeypatch, is_error=True)
    result = registry.call("fake.echo", {"q": "hi"}, workspace=".", timeout=5)
    assert result.ok is False
    assert result.error_code == "tool_exception"


def test_http_403_maps_to_permission_denied(monkeypatch):
    # 发现阶段正常（initialize / tools/list 200），调用阶段 403 → permission_denied。
    registry, registered = _register(monkeypatch, status=403)
    assert registered == ["fake.echo"]
    result = registry.call("fake.echo", {"q": "hi"}, workspace=".", timeout=5)
    assert result.ok is False
    assert result.error_code == "permission_denied"


_CONFIGS = (
    McpServerConfig(name="meta", url="https://meta.example/mcp"),
    McpServerConfig(name="a_share", url="https://a.example/mcp"),
)


def test_servers_from_config_uses_configured_endpoints():
    servers = mcp_servers_from_config(_CONFIGS, {"JAGENT_MCP_API_KEY": "secret"})
    assert [s.name for s in servers] == ["meta", "a_share"]
    assert all(s.api_key == "secret" for s in servers)
    assert servers[0].url == "https://meta.example/mcp"
    assert servers[1].url == "https://a.example/mcp"


def test_missing_key_disables_with_warning(caplog):
    """清单非空但缺 key：警告并整体关闭（与 model.from_env 凭证降级同族），不拒启动。"""
    with caplog.at_level(logging.WARNING, logger="jagent.adapters.mcp"):
        assert mcp_servers_from_config(_CONFIGS, {}) == []
    assert any("JAGENT_MCP_API_KEY" in record.getMessage() for record in caplog.records)


def test_legacy_key_aliases_are_dead():
    """key 只认 JAGENT_MCP_API_KEY：历史别名是兼容 shim（AGENTS §2.5），一律无效。"""
    legacy = {"FUYAO_API_KEY": "x", "tonghuashun-key": "y", "API_KEY": "z"}
    assert mcp_servers_from_config(_CONFIGS, legacy) == []


def test_empty_config_list_needs_no_key():
    """清单为空 = MCP 关闭，不需要 key 也不告警。"""
    assert mcp_servers_from_config((), {}) == []


# --------------------------------------------------------------------------- #
# D-083：代理兼容——loopback 直连，外部端点尊重平台代理
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        ("http://127.0.0.1:8030/mcp", True),
        ("http://127.9.9.9/mcp", True),
        ("http://localhost:8030/mcp", True),
        ("http://LOCALHOST:8030/mcp", True),
        ("http://[::1]:8030/mcp", True),
        ("https://fuyao.aicubes.cn/mcp/meta", False),
        ("http://192.168.1.10:8030/mcp", False),
    ],
)
def test_loopback_classifier(url: str, expected: bool) -> None:
    assert _is_loopback(url) is expected


def _spy_post(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    captured: dict[str, Any] = {}

    def spy(
        url: str,
        json: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
        timeout: float | None = None,
        **kwargs: Any,
    ) -> httpx.Response:
        captured["url"] = url
        captured["kwargs"] = kwargs
        return httpx.Response(200, json={"jsonrpc": "2.0", "id": 9, "result": {}})

    monkeypatch.setattr("jagent.adapters.mcp.httpx.post", spy)
    return captured


def test_loopback_endpoint_connects_direct(monkeypatch: pytest.MonkeyPatch) -> None:
    """loopback 端点永远直连：Windows 上 trust_env 会经 urllib.getproxies() 回退读
    注册表系统代理，把 127.0.0.1 的请求送进 Clash 拿到 502（D-083 现场根因）。"""
    captured = _spy_post(monkeypatch)
    MCPClient("http://127.0.0.1:8030/mcp").initialize()
    assert captured["kwargs"]["trust_env"] is False


def test_external_endpoint_honors_platform_proxy(monkeypatch: pytest.MonkeyPatch) -> None:
    """外部端点保持尊重平台代理配置（Linux env 变量 / Windows 注册表系统代理）——
    用户开着 Clash，fuyao 此前一直经代理正常工作，不得回归。"""
    captured = _spy_post(monkeypatch)
    MCPClient("https://fuyao.aicubes.cn/mcp/meta").initialize()
    assert captured["kwargs"]["trust_env"] is True


# --------------------------------------------------------------------------- #
# D-084：capability hint 匹配按词边界——子串误伤把只读行情工具判成不可逆
# --------------------------------------------------------------------------- #


def test_capability_hints_are_word_bounded():
    """Given 描述含 "offset"（分页），When 判定能力，Then "set" 子串不得误命中
    ——现场：a_share.get_a_share_prices_snapshot 因描述出现 offset 被判
    IRREVERSIBLE → LLMPlanner 强制 gated → mcp_quote 卡 waiting_human。"""
    from jagent.contracts import SideEffect
    from jagent.adapters.mcp import _tool_capability

    side, _idem, readonly = _tool_capability(
        {"name": "get_prices_snapshot", "description": "遍历全量 A 股代码表并按 limit/offset 分页返回"}
    )
    assert side is SideEffect.NONE and readonly is True

    side2, _idem2, readonly2 = _tool_capability(
        {"name": "set_config", "description": "set the config value on the server"}
    )
    assert side2 is not SideEffect.NONE and readonly2 is False
