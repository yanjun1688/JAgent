"""DSH 驱动的自然语言 AI Copilot 引擎与路由测试。"""

from __future__ import annotations

import json
import threading
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from jagent.pes.copilot.engine import guard_final_reply
from jagent.pes.copilot.fs_tools import register_fs_tools
from jagent.pes.copilot.mcp_bridge import McpToolBridge, friendly_mcp_error
from jagent.pes.copilot.tools import CopilotToolRegistry
from jagent.pes.ports import ModelReply, ToolCall
from jagent.pes.wiring import build_pes, create_app


class _ScriptedCopilotModel:
    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []
        self._step = 0

    def complete(
        self,
        *,
        system: str,
        prompt: str,
        temperature: float = 0.0,
        thinking: str | None = None,
    ) -> ModelReply:
        self.calls.append({"system": system, "prompt": prompt})
        self._step += 1
        if self._step == 1:
            return ModelReply(text=json.dumps({"action": "call_tool", "tool": "ops_list_services", "args": {}}))
        if self._step == 2:
            return ModelReply(text=json.dumps({"action": "call_tool", "tool": "studio_list_projects", "args": {}}))
        return ModelReply(
            text=json.dumps({"action": "final", "reply": "已为您检查当前运维服务与 API 测试项目。"}, ensure_ascii=False)
        )


def test_copilot_tools_and_session_lifecycle(tmp_path: Path) -> None:
    app = build_pes(tmp_path, model=_ScriptedCopilotModel(), with_mcp=False)
    client = TestClient(create_app(app))

    tools = client.get("/api/copilot/tools").json()["tools"]
    names = {t["name"] for t in tools}
    assert "ops_list_services" in names
    assert "studio_start_run" in names
    assert "context_compact_session" in names

    assert client.get("/api/copilot/sessions/chat_missing").status_code == 404
    assert client.delete("/api/copilot/sessions/chat_missing").status_code == 404

    created = client.post("/api/copilot/sessions", json={"title": "巡检会话"}).json()
    sid = created["session_id"]
    assert sid.startswith("chat_")

    listed = client.get("/api/copilot/sessions").json()["sessions"]
    assert any(s["session_id"] == sid for s in listed)

    assert client.delete(f"/api/copilot/sessions/{sid}").status_code == 200
    assert client.get(f"/api/copilot/sessions/{sid}").status_code == 404


def test_copilot_multi_step_tool_dispatch_and_dsh_prefix_stability(tmp_path: Path) -> None:
    model = _ScriptedCopilotModel()
    app = build_pes(tmp_path, model=model, with_mcp=False)
    client = TestClient(create_app(app))

    sid = client.post("/api/copilot/sessions", json={"title": "自然语言编排"}).json()["session_id"]
    resp = client.post(
        f"/api/copilot/sessions/{sid}/messages",
        json={"content": "帮我查看当前所有的运维服务和 API 测试项目"},
    )
    assert resp.status_code == 200
    data = resp.json()
    assert "已为您检查" in data["reply"]
    assert [t["tool"] for t in data["tool_calls"]] == ["ops_list_services", "studio_list_projects"]
    assert all(t["ok"] is True for t in data["tool_calls"])
    assert data["context"]["latest_prefix_hash"]

    # 第二轮请求保持相同 Prefix Hash（KV Cache 稳定）
    resp2 = client.post(f"/api/copilot/sessions/{sid}/messages", json={"content": "再帮我看一下"})
    assert resp2.status_code == 200
    assert resp2.json()["context"]["unique_prefix_hashes"] == 1
    # Tool calls/results from the first turn are derived history, not a one-turn prompt hack.
    second_turn_prompt = model.calls[3]["prompt"]
    assert "ops_list_services" in second_turn_prompt
    assert "studio_list_projects" in second_turn_prompt
    assert "[tool 结果" in second_turn_prompt

    # 未知工具 Fail-Closed
    assert app.copilot_engine is not None
    bad_tool = app.copilot_engine.registry.execute("nonexistent_tool", {})
    assert bad_tool["ok"] is False

    # platform_list_llms 序列化回归：包含 LlmProviderEntry 时必须可 JSON 序列化
    assert app.llm_providers is not None
    app.llm_providers.upsert(
        {"name": "TestLLM", "provider_type": "custom", "base_url": "http://127.0.0.1:1", "api_key": "sk-1", "model": "m1"}
    )
    llm_res = app.copilot_engine.registry.execute("platform_list_llms", {})
    assert llm_res["ok"] is True
    assert json.dumps(llm_res, ensure_ascii=False)

    # 空消息 Fail-Closed 400
    assert client.post(f"/api/copilot/sessions/{sid}/messages", json={"content": "   "}).status_code == 400


def test_copilot_fs_tools_and_fail_closed_path_guard(tmp_path: Path) -> None:
    reg = CopilotToolRegistry()
    register_fs_tools(reg, tmp_path)

    write_res = reg.execute("fs_write", {"path": "docs/hello.txt", "content": "line1\nline2\n"})
    assert write_res["ok"] is True

    list_res = reg.execute("fs_list", {"path": "docs"})
    assert list_res["ok"] is True
    assert list_res["data"]["entries"][0]["name"] == "hello.txt"

    read_res = reg.execute("fs_read", {"path": "docs/hello.txt", "start_line": 2, "end_line": 2})
    assert read_res["ok"] is True
    assert read_res["data"]["content"] == "line2"

    assert reg.execute("fs_read", {"path": "../secret.txt"})["ok"] is False
    assert reg.execute("fs_write", {"path": ".env", "content": "SECRET=1"})["ok"] is False


def test_copilot_dynamic_mcp_tool_bridge(tmp_path: Path) -> None:
    class _MockMcpHandler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:  # noqa: N802
            length = int(self.headers.get("Content-Length") or 0)
            req = json.loads(self.rfile.read(length).decode("utf-8"))
            method = req.get("method")
            if method == "initialize":
                res: dict[str, Any] = {
                    "protocolVersion": "2024-11-05",
                    "capabilities": {},
                    "serverInfo": {"name": "mock-mcp", "version": "1.0"},
                }
            elif method == "tools/list":
                res = {
                    "tools": [
                        {
                            "name": "echo_ping",
                            "description": "Echo a message via MCP",
                            "inputSchema": {"type": "object", "properties": {"msg": {"type": "string"}}},
                        }
                    ]
                }
            else:
                args = (req.get("params") or {}).get("arguments") or {}
                res = {"content": [{"type": "text", "text": f"pong:{args.get('msg', '')}"}]}
            body = json.dumps({"jsonrpc": "2.0", "id": req.get("id"), "result": res}).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), _MockMcpHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        app = build_pes(tmp_path, model=_ScriptedCopilotModel(), with_mcp=False)
        client = TestClient(create_app(app))
        assert client.post("/api/environments/deactivate").status_code == 200
        url = f"http://127.0.0.1:{server.server_port}"
        assert client.post("/api/environments", json={"env_id": "demo", "name": "DemoMCP", "base_url": url}).status_code == 200
        assert client.post("/api/environments/demo/activate").status_code == 200

        tools = client.get("/api/copilot/tools").json()["tools"]
        mcp_tools = [t for t in tools if t["category"] == "mcp"]
        assert any(t["name"] == "mcp_demo_echo_ping" for t in mcp_tools), mcp_tools

        assert app.copilot_engine is not None
        call_res = app.copilot_engine.registry.execute("mcp_demo_echo_ping", {"msg": "hi"})
        assert call_res["ok"] is True
        assert "pong:hi" in json.dumps(call_res["data"])
    finally:
        server.shutdown()
        server.server_close()


def test_copilot_artifact_offload_and_context_overflow_retry(tmp_path: Path) -> None:
    class _OverflowRetryModel:
        def __init__(self) -> None:
            self.prompts: list[str] = []
            self.calls = 0

        def complete(
            self,
            *,
            system: str,
            prompt: str,
            temperature: float = 0.0,
            thinking: str | None = None,
        ) -> ModelReply:
            self.prompts.append(prompt)
            self.calls += 1
            if self.calls == 1:
                raise RuntimeError("context_length_exceeded: maximum context tokens reached")
            return ModelReply(text=json.dumps({"action": "final", "reply": "压缩后重试成功"}, ensure_ascii=False))

    model = _OverflowRetryModel()
    app = build_pes(tmp_path, model=model, with_mcp=False)
    assert app.copilot_engine is not None and app.context_log_store is not None
    app.copilot_engine.obs_char_budget = 300

    # 1) 超大工具输出自动外置 ArtifactStore，正常输出不截断
    small = app.copilot_engine._format_observation({"ok": True, "items": [1, 2, 3]})
    assert "外置" not in small
    big = app.copilot_engine._format_observation({"ok": True, "blob": "A" * 600})
    assert "/api/artifacts/" in big

    # 2) context-overflow 异常触发自动压缩并重试成功
    sid = app.copilot_engine.create_session("溢出测试")["session_id"]
    for i in range(6):
        app.context_log_store.append(sid, "turn/user", {"content": f"历史问题 {i} " + ("x" * 120)})
        app.context_log_store.append(sid, "turn/assistant", {"content": f"历史回答 {i} " + ("y" * 120)})
    res = app.copilot_engine.send_message(sid, "请总结")
    assert res["reply"] == "压缩后重试成功"
    assert res["context"]["compactions_count"] >= 1


def test_copilot_post_verify_stop_guard_native_fc_and_sse(tmp_path: Path) -> None:
    class _NativeFcModel:
        def __init__(self) -> None:
            self.step = 0

        def complete(self, *, system: str, prompt: str, temperature: float = 0.0, thinking: str | None = None) -> ModelReply:
            return ModelReply(text="fallback")

        def complete_messages(
            self,
            *,
            messages: Any,
            tools: Any = None,
            tool_choice: Any = None,
            temperature: float = 0.0,
            thinking: str | None = None,
        ) -> ModelReply:
            self.step += 1
            if self.step == 1:
                return ModelReply(
                    text="",
                    tool_calls=(
                        ToolCall(id="tc_1", name="fs_write", arguments=json.dumps({"path": "out.txt", "content": "abc"})),
                    ),
                )
            return ModelReply(text="已写入 out.txt 并通过读回校验。")

    # 1) Stop Guard：0 工具调用却宣称“已重启”必被标记
    guarded, meta = guard_final_reply("已经为您重启了 store 服务。", [])
    assert meta["grounded"] is False
    assert "未调用任何业务工具" in guarded

    # 2) 原生 Function Calling + Post-Tool Verifier + SSE 流式接口
    app = build_pes(tmp_path, model=_NativeFcModel(), with_mcp=False)
    client = TestClient(create_app(app))
    sid = client.post("/api/copilot/sessions", json={"title": "SSE 测试"}).json()["session_id"]

    with client.stream("POST", f"/api/copilot/sessions/{sid}/messages/stream", json={"content": "写入 out.txt"}) as resp:
        assert resp.status_code == 200
        body = resp.read().decode("utf-8")

    assert "event: status" in body
    assert "event: tool_start" in body
    assert "event: tool_end" in body
    assert "event: delta" in body
    assert "event: done" in body
    assert '"verified": true' in body
    assert (Path.cwd() / "out.txt").is_file()
    (Path.cwd() / "out.txt").unlink(missing_ok=True)


def test_copilot_native_overflow_retry_keeps_tool_evidence(tmp_path: Path) -> None:
    sentinel = "TOOL_OBSERVATION_42"
    probe = Path.cwd() / f"jagent_overflow_probe_{uuid.uuid4().hex[:8]}.txt"
    probe.write_text(sentinel, encoding="utf-8")

    class _NativeOverflowModel:
        def __init__(self) -> None:
            self.native_calls: list[list[dict[str, Any]]] = []
            self.summary_calls = 0

        def complete(
            self,
            *,
            system: str,
            prompt: str,
            temperature: float = 0.0,
            thinking: str | None = None,
        ) -> ModelReply:
            self.summary_calls += 1
            return ModelReply(text="简短摘要")

        def complete_messages(
            self,
            *,
            messages: Any,
            tools: Any = None,
            tool_choice: Any = None,
            temperature: float = 0.0,
            thinking: str | None = None,
        ) -> ModelReply:
            self.native_calls.append([dict(message) for message in messages])
            if len(self.native_calls) == 1:
                return ModelReply(
                    text="",
                    tool_calls=(
                        ToolCall(
                            id="tc_keep_evidence",
                            name="fs_read",
                            arguments=json.dumps({"path": probe.name}),
                        ),
                    ),
                )
            if len(self.native_calls) == 2:
                raise RuntimeError("context_length_exceeded: maximum context tokens reached")
            return ModelReply(text="已读取探针文件。")

    try:
        model = _NativeOverflowModel()
        app = build_pes(tmp_path, model=model, with_mcp=False)
        assert app.copilot_engine is not None and app.context_log_store is not None
        sid = app.copilot_engine.create_session("原生溢出重试")["session_id"]
        for i in range(3):
            app.context_log_store.append(sid, "turn/user", {"content": f"历史问题 {i} " + ("x" * 120)})
            app.context_log_store.append(sid, "turn/assistant", {"content": f"历史回答 {i} " + ("y" * 120)})

        result = app.copilot_engine.send_message(sid, "请读取上面的探针文件")
        assert result["reply"] == "已读取探针文件。"
        assert len(model.native_calls) == 3
        assert model.summary_calls >= 1

        retry_messages = model.native_calls[2]
        roles = [message["role"] for message in retry_messages]
        assert roles[0] == "system"
        assert roles.count("assistant") >= 1 and "tool" in roles
        tool_messages = [message for message in retry_messages if message["role"] == "tool"]
        assert any(sentinel in str(message["content"]) for message in tool_messages)
        assert any(
            message.get("tool_calls")
            and message["tool_calls"][0]["id"] == "tc_keep_evidence"
            for message in retry_messages
            if message["role"] == "assistant"
        )
        kinds = [event.kind for event in app.context_log_store.read_events(sid)]
        assert kinds.count("compaction/end") == 1
        assert "turn/assistant_tool_calls" in kinds
        latest_request_context = [
            event.payload
            for event in app.context_log_store.read_events(sid)
            if event.kind == "request/context"
        ][-1]
        assert latest_request_context.get("repriced_after_compaction") is True
        assert result["context"]["total_tokens_est"] == latest_request_context["total_tokens_est"]
    finally:
        probe.unlink(missing_ok=True)


def test_friendly_mcp_error_and_health_snapshot(tmp_path: Path) -> None:
    assert (
        friendly_mcp_error(OSError("[WinError 10061] 由于目标计算机积极拒绝，无法连接。"), "http://127.0.0.1:8932/mcp")
        == "本机服务未启动（端口 8932 未监听）"
    )
    assert "连接超时" in friendly_mcp_error(TimeoutError("timed out"), "https://example.com/mcp")
    assert "认证失败" in friendly_mcp_error(RuntimeError("HTTP 401 Unauthorized"), "https://example.com/mcp")

    app = build_pes(tmp_path, model=_ScriptedCopilotModel(), with_mcp=False)
    client = TestClient(create_app(app))
    assert client.post("/api/environments/deactivate").status_code == 200
    assert (
        client.post(
            "/api/environments",
            json={
                "env_id": "ego_demo",
                "name": "ego_demo",
                "base_url": "http://127.0.0.1:59999/mcp",
                "start_command": "echo demo",
            },
        ).status_code
        == 200
    )
    assert client.post("/api/environments/ego_demo/activate").status_code == 200
    bridge = McpToolBridge(app.environments, timeout_s=0.6)
    assert bridge.list_specs() == []
    snap = bridge.health_snapshot()
    assert snap["ego_demo"]["status"] == "offline"
    assert "ego_demo" in bridge.offline_summary_text()

    bridge.record_probe(
        "ego_demo",
        ok=True,
        tools_count=3,
        detail="已连接 · 3 工具",
        url="http://127.0.0.1:59999/mcp",
    )
    assert bridge.health_snapshot()["ego_demo"]["status"] == "online"
    assert bridge.health_snapshot()["ego_demo"]["tools_count"] == 3


def test_probe_all_environments_endpoint(tmp_path: Path) -> None:
    app = build_pes(tmp_path, model=_ScriptedCopilotModel(), with_mcp=False)
    client = TestClient(create_app(app))
    assert client.post("/api/environments/deactivate").status_code == 200
    assert (
        client.post(
            "/api/environments",
            json={
                "env_id": "local_unstarted",
                "name": "local_unstarted",
                "base_url": "http://127.0.0.1:59998/mcp",
            },
        ).status_code
        == 200
    )
    assert client.post("/api/environments/local_unstarted/activate").status_code == 200

    res = client.post("/api/environments/probe-all")
    assert res.status_code == 200
    body = res.json()
    assert body["ok"] is True
    assert body["total"] >= 1
    assert body["offline"] >= 1
    assert body["health"]["local_unstarted"]["status"] == "offline"
    assert "59998" in body["health"]["local_unstarted"]["detail"]
