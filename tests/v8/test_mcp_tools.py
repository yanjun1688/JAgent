"""MCP 适配器回归测试（不联网）。

用 monkeypatch 替换 `httpx.post`，验证：
* `tools/list` 发现 → 注册进 ToolRegistry，名字带服务前缀；
* `tools/call` 成功 → `ToolResult.data["data"]` 是载荷；
* 业务码非 0 / isError / HTTP 4xx → 收敛成 ToolResult，不抛穿；
* `mcp_servers_from_config` 的 key 识别与缺 key 降级（D-082：清单在 config/mcp.toml）。
"""

from __future__ import annotations

import logging

import httpx

from jagent.adapters.mcp import (
    McpServer,
    _build_tool,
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
    def fake_post(url, json=None, headers=None, timeout=None):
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
    assert check_plan(Plan(steps=(Step(id="s1", tool="fake.echo"),)), {"fake.echo": spec}) == []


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
