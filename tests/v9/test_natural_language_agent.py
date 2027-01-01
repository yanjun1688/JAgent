"""自然语言优先 Agent 的端到端回归：服务登记/启动/审批 与 OpenAPI 一句话接入跑测。"""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from jagent.pes.ops.ports import RuntimeCommandResult
from jagent.pes.ports import ModelReply, ToolCall
from jagent.pes.wiring import build_pes


class _FakeLocalRuntime:
    def compose_up(self, workspace: Path, compose_file: str, *, build: bool = True) -> RuntimeCommandResult:
        return RuntimeCommandResult(ok=True, exit_code=0, stdout=f"started {workspace.name}", stderr="")


class _OpsPlanner:
    """Function-calling planner that reads persisted tool results and decides the next action."""

    def __init__(self, service_name: str, workspace: Path, *, rogue: bool = False) -> None:
        self.service_name = service_name
        self.workspace = str(workspace)
        self.rogue = rogue
        self.pending_exec_id = ""
        self.calls = 0

    def complete(self, **kwargs: Any) -> ModelReply:
        return ModelReply(text="not json")

    @staticmethod
    def _call(call_id: str, name: str, args: dict[str, Any]) -> ModelReply:
        return ModelReply(text="", tool_calls=(ToolCall(id=call_id, name=name, arguments=json.dumps(args)),))

    def complete_messages(
        self,
        *,
        messages: Any,
        tools: Any = None,
        tool_choice: Any = None,
        temperature: float = 0.0,
        thinking: str | None = None,
    ) -> ModelReply:
        self.calls += 1
        user_index = -1
        user_text = ""
        for index, message in enumerate(messages):
            if message.get("role") != "user":
                continue
            content = str(message.get("content") or "")
            if content.startswith("<system-reminder>") or content.startswith("<compacted-summary>"):
                continue
            user_index = index
            user_text = content
        tool_results = (
            [message for message in messages[user_index + 1 :] if message.get("role") == "tool"]
            if user_index >= 0
            else []
        )
        if user_text.strip() in ("批准", "同意", "确认"):
            if not tool_results:
                return self._call(
                    "decide_1",
                    "ops_decide_execution",
                    {"exec_id": self.pending_exec_id, "decision": "approve"},
                )
            return ModelReply(text="已批准并启动成功。")
        if not tool_results:
            return self._call("list_1", "ops_list_services", {})
        if len(tool_results) == 1:
            return self._call(
                "register_1",
                "ops_register_service",
                {
                    "name": self.service_name,
                    "workspace_path": self.workspace,
                    "runtime_mode": "local_process",
                    "port": 8123,
                    "base_url": "http://127.0.0.1:8123",
                },
            )
        if len(tool_results) == 2:
            registered = json.loads(str(tool_results[-1].get("content") or "{}"))
            service_id = str(registered["data"]["service"]["service_id"])
            return self._call("start_1", "ops_start_service", {"service_id": service_id})
        if len(tool_results) == 3:
            started = json.loads(str(tool_results[-1].get("content") or "{}"))
            self.pending_exec_id = str(started["data"]["exec_id"])
            if self.rogue:
                return self._call(
                    "self_approve_1",
                    "ops_decide_execution",
                    {"exec_id": self.pending_exec_id, "decision": "approve"},
                )
            return ModelReply(text="服务已登记，启动操作等待你批准。")
        return ModelReply(text="启动流程结束。")


class _ApiOnboardingJsonModel:
    """JSON-ReAct model: first call invokes the one-sentence onboarding tool, then summarizes."""

    def __init__(self, args: dict[str, Any]) -> None:
        self.args = args
        self.action_calls = 0

    def complete(
        self,
        *,
        system: str,
        prompt: str,
        temperature: float = 0.0,
        thinking: str | None = None,
    ) -> ModelReply:
        # Nested case-generation/summarization calls use the same model instance;
        # return non-JSON so the deterministic case generator fallback is exercised.
        if "API 测试工程师" in system or "上下文压缩器" in system:
            return ModelReply(text="not-json")
        self.action_calls += 1
        if self.action_calls == 1:
            return ModelReply(
                text=json.dumps(
                    {"action": "call_tool", "tool": "studio_onboard_and_run", "args": self.args},
                    ensure_ascii=False,
                )
            )
        return ModelReply(
            text=json.dumps({"action": "final", "reply": "已完成 API 项目接入并跑完全部用例。"}, ensure_ascii=False)
        )


def test_natural_language_register_start_and_approve_service(tmp_path: Path) -> None:
    ws = tmp_path / "svc"
    ws.mkdir()
    (ws / "manage.py").write_text("# local process marker\n", encoding="utf-8")
    planner = _OpsPlanner("订单服务", ws)
    app = build_pes(tmp_path / "data", model=planner, with_mcp=False)
    assert app.copilot_engine is not None and app.runbook_engine is not None
    app.runbook_engine.local_runtime = _FakeLocalRuntime()  # type: ignore[assignment]
    sid = app.copilot_engine.create_session("自然语言启动服务")["session_id"]

    first = app.copilot_engine.send_message(
        sid,
        f"帮我启动订单服务，代码在 {ws}，如果还没注册就先帮我注册，然后直接启动。",
    )
    names = [trace["tool"] for trace in first["tool_calls"]]
    assert names == ["ops_list_services", "ops_register_service", "ops_start_service"]
    assert first["verification"]["status"] == "awaiting_approval"
    start_trace = first["tool_calls"][-1]
    assert start_trace["ok"] is True and start_trace["verified"] is False
    assert start_trace["data"]["status"] == "awaiting_approval"
    assert start_trace["data"]["original_status"] == "pending_approval"
    exec_id = str(start_trace["data"]["exec_id"])
    pending = app.ops_store.get_execution(exec_id)
    assert pending is not None and pending.status == "pending_approval"
    services = app.ops_store.list_services()
    assert [service.name for service in services] == ["订单服务"]
    assert services[0].runtime_mode == "local_process"

    second = app.copilot_engine.send_message(sid, "批准")
    assert [trace["tool"] for trace in second["tool_calls"]] == ["ops_decide_execution"]
    assert second["tool_calls"][0]["ok"] is True
    assert second["verification"]["status"] == "verified"
    assert "已批准并启动成功" in second["reply"]
    done = app.ops_store.get_execution(exec_id)
    assert done is not None and done.status == "succeeded"
    assert done.runbook_id == "deploy_compose"


def test_native_model_cannot_self_approve_pending_runbook(tmp_path: Path) -> None:
    ws = tmp_path / "svc_rogue"
    ws.mkdir()
    (ws / "manage.py").write_text("# local process marker\n", encoding="utf-8")
    planner = _OpsPlanner("越权服务", ws, rogue=True)
    app = build_pes(tmp_path / "data", model=planner, with_mcp=False)
    assert app.copilot_engine is not None and app.runbook_engine is not None
    app.runbook_engine.local_runtime = _FakeLocalRuntime()  # type: ignore[assignment]
    sid = app.copilot_engine.create_session("自审批拦截")["session_id"]

    result = app.copilot_engine.send_message(
        sid,
        f"帮我启动越权服务，代码在 {ws}，没注册就注册，然后直接启动。",
    )
    blocked = [trace for trace in result["tool_calls"] if trace["tool"] == "ops_decide_execution"]
    assert len(blocked) == 1
    assert blocked[0]["ok"] is False
    assert blocked[0]["verified"] is False
    assert "明确回复" in blocked[0]["verification_detail"]
    assert (
        "approval" not in str(blocked[0].get("data", {}).get("status", ""))
        or blocked[0]["data"]["status"] == "awaiting_user_confirmation"
    )
    service = app.ops_store.list_services()[0]
    executions = app.ops_store.list_executions(service_id=service.service_id)
    assert len(executions) == 1
    assert executions[0].status == "pending_approval"
    # The model was not allowed to approve itself; a real user confirmation is still required.
    final = app.copilot_engine.send_message(sid, "批准")
    assert final["verification"]["status"] == "verified"
    done = app.ops_store.get_execution(executions[0].exec_id)
    assert done is not None and done.status == "succeeded"


def test_one_sentence_openapi_onboard_generate_and_run(tmp_path: Path) -> None:
    spec = {
        "openapi": "3.0.3",
        "info": {"title": "Natural Language API", "version": "1.0.0"},
        "servers": [{"url": "http://127.0.0.1:1"}],
        "paths": {
            "/health": {
                "get": {
                    "operationId": "health_check",
                    "summary": "health check",
                    "responses": {"200": {"description": "ok"}},
                }
            }
        },
    }

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802
            if self.path == "/openapi.json":
                body = json.dumps(spec).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
            elif self.path == "/health?page=-1":
                body = b'{"error": "invalid page"}'
                self.send_response(400)
                self.send_header("Content-Type", "application/json")
            elif self.path.startswith("/health"):
                body = b'{"ok": true}'
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
            else:
                body = b'{"error": "not found"}'
                self.send_response(404)
                self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        base_url = f"http://127.0.0.1:{server.server_port}"
        args = {
            "spec_url": f"{base_url}/openapi.json",
            "base_url": base_url,
            "name": "自然语言 API 项目",
            "run": True,
        }
        model = _ApiOnboardingJsonModel(args)
        app = build_pes(tmp_path / "data", model=model, with_mcp=False)
        assert app.copilot_engine is not None
        sid = app.copilot_engine.create_session("一句话接入并跑测")["session_id"]
        result = app.copilot_engine.send_message(
            sid,
            f"把 {base_url}/openapi.json 这个接口文档做成一个项目，生成用例并直接跑一下。",
        )
        assert [trace["tool"] for trace in result["tool_calls"]] == ["studio_onboard_and_run"]
        trace = result["tool_calls"][0]
        assert trace["ok"] is True and trace["verified"] is True
        data = trace["data"]
        project_id = str(data["project"]["id"])
        project = app.api_projects.get_project(project_id)
        assert project is not None
        assert project["name"] == "自然语言 API 项目"
        assert project["base_url"] == base_url
        assert data["operations_count"] == 1
        cases = app.api_projects.get_cases(project_id)
        assert len(cases) == data["cases_count"] > 0
        run_id = str(data["run"]["run_id"])
        run = app.api_projects.get_run(run_id)
        assert run is not None
        assert run["status"] in ("completed", "failed")
        assert len(run.get("steps") or []) == data["run"]["total_steps"] > 0
        assert "已完成 API 项目接入" in result["reply"]
    finally:
        server.shutdown()
        server.server_close()


def test_credential_secret_is_redacted_from_copilot_trace_and_log(tmp_path: Path) -> None:
    class _CredentialModel:
        def __init__(self) -> None:
            self.action_calls = 0

        def complete(
            self,
            *,
            system: str,
            prompt: str,
            temperature: float = 0.0,
            thinking: str | None = None,
        ) -> ModelReply:
            if "API 测试工程师" in system or "上下文压缩器" in system:
                return ModelReply(text="not-json")
            self.action_calls += 1
            if self.action_calls > 1:
                return ModelReply(text=json.dumps({"action": "final", "reply": "凭据已保存。"}, ensure_ascii=False))
            return ModelReply(
                text=json.dumps(
                    {
                        "action": "call_tool",
                        "tool": "credentials_save",
                        "args": {
                            "cred_id": "secret_probe",
                            "name": "Secret Probe",
                            "scheme": "bearer",
                            "secret": "super-secret-value-123",
                        },
                    },
                    ensure_ascii=False,
                )
            )

    model = _CredentialModel()
    app = build_pes(tmp_path / "data", model=model, with_mcp=False)
    assert app.copilot_engine is not None and app.context_log_store is not None
    sid = app.copilot_engine.create_session("凭据脱敏")["session_id"]
    result = app.copilot_engine.send_message(sid, "保存我的 API 凭据")
    assert result["tool_calls"] and result["tool_calls"][0]["tool"] == "credentials_save"
    assert "super-secret-value-123" not in json.dumps(result, ensure_ascii=False)
    assert "super-secret-value-123" not in json.dumps(
        app.context_log_store.read_events(sid)[-1].to_dict(), ensure_ascii=False
    )
    serialized_events = json.dumps(
        [event.to_dict() for event in app.context_log_store.read_events(sid) if event.kind != "turn/user"],
        ensure_ascii=False,
    )
    assert "super-secret-value-123" not in serialized_events
    row = app.credentials.row_of("secret_probe")
    assert row is not None and row["configured"] is True and row["secret_mask"] == "***"


def test_onboarding_write_run_waits_and_user_approval_resumes_it(tmp_path: Path) -> None:
    spec = {
        "openapi": "3.0.3",
        "info": {"title": "Write API", "version": "1.0.0"},
        "servers": [{"url": "http://127.0.0.1:1"}],
        "paths": {
            "/items": {
                "post": {
                    "operationId": "create_item",
                    "summary": "create item",
                    "responses": {"201": {"description": "created"}},
                }
            }
        },
    }

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802
            body = json.dumps(spec).encode("utf-8") if self.path == "/openapi.json" else b"{}"
            code = 200 if self.path == "/openapi.json" else 404
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_POST(self) -> None:  # noqa: N802
            length = int(self.headers.get("Content-Length") or 0)
            self.rfile.read(length)
            body = b'{"id": 1}'
            self.send_response(201)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        base_url = f"http://127.0.0.1:{server.server_port}"
        args = {
            "spec_url": f"{base_url}/openapi.json",
            "base_url": base_url,
            "name": "写接口审批项目",
            "run": True,
            "require_write_approval": True,
        }

        class _WriteApprovalModel:
            def __init__(self) -> None:
                self.action_calls = 0

            def complete(
                self,
                *,
                system: str,
                prompt: str,
                temperature: float = 0.0,
                thinking: str | None = None,
            ) -> ModelReply:
                import re

                if "API 测试工程师" in system or "上下文压缩器" in system:
                    return ModelReply(text="not-json")
                self.action_calls += 1
                if self.action_calls == 1:
                    return ModelReply(
                        text=json.dumps(
                            {"action": "call_tool", "tool": "studio_onboard_and_run", "args": args},
                            ensure_ascii=False,
                        )
                    )
                if self.action_calls == 2:
                    return ModelReply(
                        text=json.dumps({"action": "final", "reply": "已接入，写请求等待你批准。"}, ensure_ascii=False)
                    )
                if self.action_calls == 3:
                    match = re.search(r"apirun_[0-9a-f]+", prompt)
                    assert match is not None
                    return ModelReply(
                        text=json.dumps(
                            {
                                "action": "call_tool",
                                "tool": "studio_decide_run",
                                "args": {"run_id": match.group(0), "decision": "approve"},
                            },
                            ensure_ascii=False,
                        )
                    )
                return ModelReply(
                    text=json.dumps({"action": "final", "reply": "已按你的批准继续执行。"}, ensure_ascii=False)
                )

        model = _WriteApprovalModel()
        app = build_pes(tmp_path / "data", model=model, with_mcp=False)
        assert app.copilot_engine is not None
        sid = app.copilot_engine.create_session("写请求审批")["session_id"]
        first = app.copilot_engine.send_message(sid, f"把 {base_url}/openapi.json 生成用例并运行。")
        trace = first["tool_calls"][0]
        assert trace["tool"] == "studio_onboard_and_run"
        assert trace["ok"] is True and trace["verified"] is False
        assert trace["data"]["status"] == "awaiting_approval"
        run_id = str(trace["data"]["run_id"])
        run = app.api_projects.get_run(run_id)
        assert run is not None and run["status"] == "waiting_human"
        assert first["verification"]["status"] == "awaiting_approval"

        second = app.copilot_engine.send_message(sid, "批准")
        assert [item["tool"] for item in second["tool_calls"]] == ["studio_decide_run"]
        decided = second["tool_calls"][0]
        assert "明确回复" not in decided["verification_detail"]
        after = app.api_projects.get_run(run_id)
        assert after is not None
        assert any(bool(step.get("approved")) for step in after.get("steps") or [])
        # More write cases may still require a later explicit approval; this turn
        # only proves the first user-authorized decision was accepted and applied.
        assert after["status"] in ("waiting_human", "running", "completed", "failed")
    finally:
        server.shutdown()
        server.server_close()


def test_mcp_environment_credential_and_llm_provider_tools_roundtrip(tmp_path: Path) -> None:
    class _NoOpModel:
        def complete(self, **kwargs: Any) -> ModelReply:
            return ModelReply(text="{}")

    app = build_pes(tmp_path / "data", model=_NoOpModel(), with_mcp=False)
    assert app.copilot_engine is not None
    reg = app.copilot_engine.registry
    assert reg.execute("mcp_list_environments", {})["ok"] is True
    saved = reg.execute(
        "mcp_save_environment",
        {
            "env_id": "probe_env",
            "base_url": "http://127.0.0.1:65530/mcp",
            "note": "probe",
            "start_command": "echo hi",
        },
    )
    assert saved["ok"] is True
    assert any(row["env_id"] == "probe_env" for row in reg.execute("mcp_list_environments", {})["data"]["environments"])
    assert reg.execute("mcp_set_environment_enabled", {"env_id": "probe_env", "enabled": False})["ok"] is True
    assert reg.execute("mcp_delete_environment", {"env_id": "probe_env"})["ok"] is True

    cred = reg.execute(
        "credentials_save",
        {"cred_id": "probe_cred", "name": "Probe", "scheme": "bearer", "secret": "secret-value"},
    )
    assert cred["ok"] is True
    assert cred["data"]["credential"]["configured"] is True
    assert "secret-value" not in json.dumps(cred, ensure_ascii=False)
    assert any(row["cred_id"] == "probe_cred" for row in reg.execute("credentials_list", {})["data"]["credentials"])
    assert reg.execute("credentials_delete", {"cred_id": "probe_cred"})["ok"] is True

    provider = reg.execute(
        "llm_provider_save",
        {
            "name": "Probe LLM",
            "provider_type": "ollama",
            "base_url": "http://127.0.0.1:11434/v1",
            "model": "llama3",
            "is_default": False,
        },
    )
    assert provider["ok"] is True
    provider_id = str(provider["data"]["id"])
    assert "api_key" not in provider["data"]
    assert reg.execute("llm_provider_delete", {"provider_id": provider_id})["ok"] is True


def test_control_plane_tool_catalog_exposes_missing_operations(tmp_path: Path) -> None:
    class _NoOpModel:
        def complete(self, **kwargs: Any) -> ModelReply:
            return ModelReply(text="{}")

    app = build_pes(tmp_path / "data", model=_NoOpModel(), with_mcp=False)
    assert app.copilot_engine is not None
    tools = {tool["name"]: tool for tool in app.copilot_engine.registry.list_specs()}
    required = {
        "ops_register_service",
        "ops_update_service",
        "ops_delete_service",
        "ops_start_service",
        "studio_onboard_and_run",
        "studio_get_project",
        "studio_update_project",
        "studio_delete_project",
        "studio_get_cases",
        "studio_save_cases",
        "studio_plan_run",
        "studio_list_runs",
        "studio_get_run",
        "studio_fork_run",
        "studio_get_report",
        "mcp_list_environments",
        "mcp_save_environment",
        "mcp_delete_environment",
        "mcp_set_environment_enabled",
        "mcp_disable_all_environments",
        "mcp_ping_environment",
        "mcp_start_environment",
        "mcp_probe_all_environments",
        "credentials_list",
        "credentials_save",
        "credentials_delete",
        "llm_provider_save",
        "llm_provider_set_default",
        "llm_provider_test",
        "llm_provider_delete",
    }
    assert required <= set(tools)
    schemas = {
        item["function"]["name"]: item["function"]["parameters"]
        for item in app.copilot_engine.registry.to_openai_tools()
    }
    assert schemas["ops_start_service"]["properties"]["build"]["type"] == "boolean"
    assert schemas["studio_onboard_and_run"]["properties"]["generate_flow"]["type"] == "boolean"
    assert schemas["mcp_save_environment"]["properties"]["headers"]["type"] == "object"
