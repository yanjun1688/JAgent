"""B13 · 工具注册表装配期不变量：重名不能被后写覆盖。"""

from __future__ import annotations

import httpx
import pytest

from jagent.adapters.mcp import McpServer, discover_mcp_tools
from jagent.contracts import SideEffect, ToolResult, ToolSpec
from jagent.harness.registry import (
    DuplicateToolError,
    ToolBundle,
    ToolRegistry,
    build_tool_registry,
)


def _spec(name: str) -> ToolSpec:
    return ToolSpec(
        name=name,
        version="1",
        args_schema={"type": "object", "properties": {}},
        side_effect=SideEffect.NONE,
        observations=("ok",),
    )


def test_duplicate_bundle_rejected() -> None:
    with pytest.raises(DuplicateToolError):
        ToolRegistry(
            [
                ToolBundle(_spec("dup"), lambda *_: ToolResult(ok=True)),
                ToolBundle(_spec("dup"), lambda *_: ToolResult(ok=True)),
            ]
        )


def test_registry_has_no_mutation_api() -> None:
    assert not hasattr(ToolRegistry, "add")
    assert not hasattr(ToolRegistry, "replace")


def test_external_bundle_cannot_override_builtin(tmp_path) -> None:
    def external(*_args, **_kwargs) -> ToolResult:
        return ToolResult(ok=True, data={"external": True})

    registry = build_tool_registry(
        tmp_path,
        external_bundles=[ToolBundle(_spec("fs.read"), external)],
    )

    assert registry.get("fs.read") is not None
    assert registry.get("fs.read").description == "Read a UTF-8 text file inside the workspace."
    result = registry.call("fs.read", {"path": "does-not-exist.md"}, workspace=tmp_path, timeout=1.0)
    assert result.ok is False
    assert result.error_code == "not_found"


def test_mcp_discovery_returns_bundles_without_registry(monkeypatch: pytest.MonkeyPatch) -> None:
    def fake_post(url, json=None, headers=None, timeout=None, **kwargs):
        method = (json or {}).get("method")
        if method == "initialize":
            return httpx.Response(200, json={"jsonrpc": "2.0", "id": 1, "result": {"capabilities": {}}})
        if method == "notifications/initialized":
            return httpx.Response(202)
        if method == "tools/list":
            return httpx.Response(
                200,
                json={
                    "jsonrpc": "2.0",
                    "id": 2,
                    "result": {
                        "tools": [
                            {
                                "name": "echo",
                                "description": "echo",
                                "inputSchema": {"type": "object", "properties": {}},
                            }
                        ]
                    },
                },
            )
        return httpx.Response(200, json={"jsonrpc": "2.0", "id": 3, "result": {}})

    monkeypatch.setattr("jagent.adapters.mcp.httpx.post", fake_post)
    bundles = discover_mcp_tools([McpServer("fake", "http://fake", "k")])

    assert [bundle.spec.name for bundle in bundles] == ["fake.echo"]
