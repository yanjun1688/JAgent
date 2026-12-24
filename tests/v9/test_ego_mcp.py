"""ego-mcp Streamable HTTP 桥接服务 TDD 测试（Hermetic stub 子进程 + MCPClient 互通）。"""

from __future__ import annotations

import sys
import threading
import time
from pathlib import Path

import httpx
import uvicorn
from fastapi.testclient import TestClient

from jagent.pes.adapters.ego_mcp import EgoCliRunner, create_ego_mcp_app
from jagent.pes.adapters.mcp import McpServer, discover_mcp_tools


def _write_fake_ego_cli(tmp_path: Path, *, mode: str = "normal") -> str:
    script = tmp_path / "fake_ego_cli.py"
    if mode == "sleep":
        body = "import time\ntime.sleep(30)\n"
    else:
        body = (
            "import sys\n"
            "args = sys.argv[1:]\n"
            "if args == ['skill']:\n"
            "    print('# ego-browser API\\nawait globalThis.ego.goto(url)')\n"
            "elif args == ['nodejs']:\n"
            "    code = sys.stdin.read()\n"
            "    if 'RAISE_ERR' in code:\n"
            "        sys.stderr.write('ReferenceError: boom\\n')\n"
            "        raise SystemExit(1)\n"
            "    print('EVAL_OK:' + code.strip())\n"
            "else:\n"
            "    sys.stderr.write('Usage: ego-browser nodejs < script.js\\n')\n"
            "    raise SystemExit(1)\n"
        )
    script.write_text(body, encoding="utf-8")
    if sys.platform == "win32":
        wrapper = tmp_path / "ego-browser.cmd"
        wrapper.write_text(f'@echo off\r\n"{sys.executable}" "{script}" %*\r\n', encoding="utf-8")
        return str(wrapper)
    wrapper = tmp_path / "ego-browser"
    wrapper.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{script}" "$@"\n', encoding="utf-8")
    wrapper.chmod(0o755)
    return str(wrapper)


def test_ego_mcp_initialize_and_tools_list_contract(tmp_path: Path) -> None:
    cli = _write_fake_ego_cli(tmp_path)
    client = TestClient(create_ego_mcp_app(EgoCliRunner(binary=cli)))

    init_resp = client.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}})
    assert init_resp.status_code == 200
    assert init_resp.json()["result"]["protocolVersion"] == "2025-06-18"

    list_resp = client.post("/mcp", json={"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}})
    assert list_resp.status_code == 200
    tools = {t["name"]: t for t in list_resp.json()["result"]["tools"]}
    assert set(tools) == {"ego_skill", "ego_eval"}
    assert tools["ego_skill"]["sideEffect"] == "none"
    assert tools["ego_eval"]["sideEffect"] == "irreversible"
    assert "useTaskSpace" in tools["ego_eval"]["description"]
    assert "PageNavigationTimeoutError" in tools["ego_eval"]["description"]
    assert "loc=role:" in tools["ego_eval"]["description"]
    assert "split('\\n').filter" in tools["ego_eval"]["description"]
    assert "勿首次盲传 subtree" in tools["ego_eval"]["description"]


def test_ego_mcp_tools_call_skill_and_eval_success(tmp_path: Path) -> None:
    cli = _write_fake_ego_cli(tmp_path)
    client = TestClient(create_ego_mcp_app(EgoCliRunner(binary=cli)))

    r1 = client.post(
        "/mcp",
        json={"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "ego_skill", "arguments": {}}},
    )
    assert r1.status_code == 200
    res1 = r1.json()["result"]
    assert res1.get("isError") is False
    assert "globalThis.ego.goto" in res1["structuredContent"]["data"]["stdout"]

    r2 = client.post(
        "/mcp",
        json={
            "jsonrpc": "2.0",
            "id": 4,
            "method": "tools/call",
            "params": {"name": "ego_eval", "arguments": {"script": "return 42"}},
        },
    )
    assert r2.status_code == 200
    res2 = r2.json()["result"]
    assert res2.get("isError") is False
    assert "EVAL_OK:return 42" in res2["structuredContent"]["data"]["stdout"]


def test_ego_mcp_rejects_invalid_args_and_unknown_tool(tmp_path: Path) -> None:
    cli = _write_fake_ego_cli(tmp_path)
    client = TestClient(create_ego_mcp_app(EgoCliRunner(binary=cli)))

    bad_eval = client.post(
        "/mcp",
        json={"jsonrpc": "2.0", "id": 5, "method": "tools/call", "params": {"name": "ego_eval", "arguments": {}}},
    )
    assert bad_eval.json()["result"]["isError"] is True

    unknown = client.post(
        "/mcp",
        json={"jsonrpc": "2.0", "id": 6, "method": "tools/call", "params": {"name": "nope", "arguments": {}}},
    )
    assert "error" in unknown.json()


def test_ego_mcp_kills_subprocess_on_timeout(tmp_path: Path) -> None:
    cli = _write_fake_ego_cli(tmp_path, mode="sleep")
    runner = EgoCliRunner(binary=cli)
    t0 = time.monotonic()
    res = runner.run_eval("await sleep(30)", timeout_s=0.3)
    elapsed = time.monotonic() - t0
    assert elapsed < 3.0
    assert res.ok is False
    assert res.timed_out is True


def test_ego_mcp_interoperates_with_jagent_mcp_client(tmp_path: Path) -> None:
    cli = _write_fake_ego_cli(tmp_path)
    app = create_ego_mcp_app(EgoCliRunner(binary=cli))
    config = uvicorn.Config(app, host="127.0.0.1", port=18932, log_level="warning")
    server = uvicorn.Server(config)
    t = threading.Thread(target=server.run, daemon=True)
    t.start()
    try:
        deadline = time.monotonic() + 10.0
        while time.monotonic() < deadline:
            try:
                if httpx.get("http://127.0.0.1:18932/healthz", timeout=1.0).status_code == 200:
                    break
            except Exception:  # noqa: BLE001
                time.sleep(0.05)
        bundles = discover_mcp_tools([McpServer(name="ego", url="http://127.0.0.1:18932/mcp")])
        by_name = {b.spec.name: b for b in bundles}
        assert set(by_name) == {"ego.ego_skill", "ego.ego_eval"}
        out = by_name["ego.ego_eval"].fn({"script": "return 'hello'"}, tmp_path, 10.0)
        assert out.ok is True
        assert "EVAL_OK:return 'hello'" in out.data["data"]["stdout"]
    finally:
        server.should_exit = True
        t.join(timeout=5.0)
