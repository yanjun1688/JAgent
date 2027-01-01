"""On-demand tool loading, pre/post hooks, and server-side tool-evidence guard tests."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from jagent.pes.copilot.engine import CopilotEngine, guard_final_reply
from jagent.pes.copilot.hooks import ToolCallContext, ToolHookDecision
from jagent.pes.copilot.spec import ToolSpec
from jagent.pes.copilot.tool_routing import initial_tool_names
from jagent.pes.copilot.tools import CopilotToolRegistry
from jagent.pes.ports import ModelReply, ToolCall
from jagent.pes.wiring import build_pes


class _NoOpModel:
    def complete(self, **kwargs: Any) -> ModelReply:
        return ModelReply(text="{}")


def _app(tmp_path: Path, model: Any) -> Any:
    app = build_pes(tmp_path / "data", model=model, with_mcp=False)
    assert app.copilot_engine is not None
    app.copilot_engine.registry.set_dynamic_provider(None)
    return app


def test_initial_tool_loading_is_intent_scoped(tmp_path: Path) -> None:
    app = _app(tmp_path, _NoOpModel())
    try:
        reg = app.copilot_engine.registry
        names = reg.known_tool_names()
        cats = reg.category_map()
        ops = initial_tool_names("帮我启动订单服务，如果没注册就先注册，然后直接启动。", names, cats)
        assert {"ops_list_services", "ops_register_service", "ops_start_service", "ops_decide_execution"} <= ops
        assert "studio_onboard_and_run" not in ops
        assert "platform_get_logs" not in ops
        assert "credentials_save" not in ops
        assert len(ops) < len(names) / 2

        api = initial_tool_names("把这个接口文档做成项目，生成用例并直接跑一下。", names, cats)
        assert {"studio_onboard_and_run", "studio_get_cases", "studio_list_runs"} <= api
        assert "ops_start_service" not in api
        assert len(api) < len(names) / 2

        chit = initial_tool_names("你好，今天怎么样", names, cats)
        assert chit <= {"platform_health", "tool_search", "tool_load"}
        assert "ops_list_services" not in chit
    finally:
        app.close()


class _DiscoveryPlanner:
    """Native planner: tries unloaded tool -> searches -> auto-loaded tool succeeds."""

    def __init__(self) -> None:
        self.seen_tool_names: list[set[str]] = []

    def complete(self, **kwargs: Any) -> ModelReply:
        return ModelReply(text="{}")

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
        self.seen_tool_names.append({item["function"]["name"] for item in (tools or [])})
        tool_results = [message for message in messages if message.get("role") == "tool"]
        count = len(tool_results)
        if count == 0:
            return self._call("try_unloaded", "platform_get_logs", {"after": -1, "limit": 5})
        if count == 1:
            return self._call("search_logs", "tool_search", {"query": "日志", "limit": 5})
        if count == 2:
            return self._call("logs_loaded", "platform_get_logs", {"after": -1, "limit": 5})
        return ModelReply(text="平台日志已读取。")


def test_tool_search_auto_loads_and_unloaded_tool_call_is_blocked(tmp_path: Path) -> None:
    planner = _DiscoveryPlanner()
    app = _app(tmp_path, planner)
    try:
        engine: CopilotEngine = app.copilot_engine
        sid = engine.create_session("on-demand discovery")["session_id"]
        result = engine.send_message(sid, "现在开始吧")
        names = [trace["tool"] for trace in result["tool_calls"]]
        assert names == ["platform_get_logs", "tool_search", "platform_get_logs"]
        blocked, searched, executed = result["tool_calls"]
        assert blocked["ok"] is False and blocked["executed"] is False
        assert blocked["data"]["status"] == "tool_not_loaded"
        assert "按需加载" in blocked["verification_detail"]
        assert searched["ok"] is True and searched["executed"] is True
        assert any(item["name"] == "platform_get_logs" for item in searched["data"]["results"])
        assert executed["ok"] is True and executed["executed"] is True
        assert isinstance(executed["data"].get("logs"), list)
        # First model step only sees the tiny initial set; after search the next step sees the loaded tool.
        assert planner.seen_tool_names[0] == {"platform_health", "tool_search", "tool_load"}
        assert "platform_get_logs" not in planner.seen_tool_names[1]
        assert "platform_get_logs" in planner.seen_tool_names[2]
        total_tools = len(app.copilot_engine.registry.known_tool_names())
        assert len(planner.seen_tool_names[0]) < total_tools / 2
    finally:
        app.close()


class _LoadPlanner:
    def __init__(self) -> None:
        self.calls = 0

    def complete(
        self, *, system: str, prompt: str, temperature: float = 0.0, thinking: str | None = None
    ) -> ModelReply:
        self.calls += 1
        if self.calls == 1:
            return ModelReply(
                text=json.dumps(
                    {"action": "call_tool", "tool": "tool_load", "args": {"tool_names": ["platform_get_logs"]}}
                )
            )
        if self.calls == 2:
            return ModelReply(
                text=json.dumps({"action": "call_tool", "tool": "platform_get_logs", "args": {"after": -1, "limit": 3}})
            )
        return ModelReply(text=json.dumps({"action": "final", "reply": "平台日志已读取。"}, ensure_ascii=False))


def test_tool_load_explicitly_activates_tool_for_next_step(tmp_path: Path) -> None:
    planner = _LoadPlanner()
    app = _app(tmp_path, planner)
    try:
        engine = app.copilot_engine
        sid = engine.create_session("tool_load")["session_id"]
        result = engine.send_message(sid, "开始吧")
        assert [trace["tool"] for trace in result["tool_calls"]] == ["tool_load", "platform_get_logs"]
        assert result["tool_calls"][0]["ok"] is True
        assert result["tool_calls"][1]["ok"] is True
        assert result["tool_calls"][1]["executed"] is True
        assert "未知工具" not in json.dumps(result, ensure_ascii=False)
    finally:
        app.close()


def test_registry_pre_and_post_hooks_can_rewrite_block_and_fail_closed() -> None:
    events: list[Any] = []
    reg = CopilotToolRegistry()

    def handler(args: dict[str, Any]) -> dict[str, Any]:
        events.append(("handler", args["x"]))
        return {"x": args["x"]}

    def pre_rewrite(ctx: ToolCallContext) -> ToolHookDecision:
        events.append(("pre_global", ctx.tool_name, ctx.args["x"], ctx.user_message))
        return ToolHookDecision(updated_args={**ctx.args, "x": ctx.args["x"] + 1})

    def pre_observe(ctx: ToolCallContext) -> None:
        events.append(("pre_tool", ctx.args["x"]))
        return None

    def post_global(ctx: ToolCallContext, result: Any) -> dict[str, Any]:
        events.append(("post_global", ctx.args["x"], result["executed"]))
        return {**dict(result), "post_audit": True}

    reg.register(
        ToolSpec(
            name="echo_x",
            category="test",
            description="echo x",
            parameters={"x": "integer"},
            parameter_types={"x": "integer"},
            is_write=False,
            handler=handler,
            pre_hooks=(pre_observe,),
            post_hooks=(lambda ctx, res: None,),
        )
    )
    reg.add_pre_hook(pre_rewrite)
    reg.add_post_hook(post_global)
    result = reg.execute("echo_x", {"x": 1}, context=ToolCallContext("s", "c1", "echo_x", {"x": 1}, "hello"))
    assert result["ok"] is True and result["verified"] is True and result["executed"] is True
    assert result["data"] == {"x": 2}
    assert result.get("post_audit") is True
    assert events == [
        ("pre_global", "echo_x", 1, "hello"),
        ("pre_tool", 2),
        ("handler", 2),
        ("post_global", 2, True),
    ]
    assert reg.execute("echo_x", {"x": 1}).get("ok") is True  # direct execute without context still runs hooks

    blocking = CopilotToolRegistry()
    blocking.register(
        ToolSpec(
            name="never",
            category="test",
            description="",
            parameters={},
            is_write=False,
            handler=lambda _a: {"ran": True},
        )
    )
    blocking.add_pre_hook(lambda _ctx: ToolHookDecision(allow=False, reason="denied by pre hook"))
    blocked = blocking.execute("never", {})
    assert blocked["ok"] is False and blocked["executed"] is False and blocked["blocked_by_hook"] is True
    assert "denied by pre hook" in blocked["verification_detail"]

    raising = CopilotToolRegistry()
    raising.register(
        ToolSpec(
            name="boom", category="test", description="", parameters={}, is_write=False, handler=lambda _a: {"ok": 1}
        )
    )
    raising.add_pre_hook(lambda _ctx: (_ for _ in ()).throw(RuntimeError("pre boom")))
    boom = raising.execute("boom", {})
    assert boom["ok"] is False and "前置钩子异常" in boom["verification_detail"]

    post_raising = CopilotToolRegistry()
    post_raising.register(
        ToolSpec(
            name="boom2", category="test", description="", parameters={}, is_write=False, handler=lambda _a: {"ok": 1}
        )
    )
    post_raising.add_post_hook(lambda _ctx, _result: (_ for _ in ()).throw(RuntimeError("post boom")))
    boom2 = post_raising.execute("boom2", {})
    assert boom2["ok"] is False and "后置钩子异常" in boom2["verification_detail"]


class _HallucinatingModel:
    def __init__(self, reply: str) -> None:
        self.reply = reply

    def complete(
        self, *, system: str, prompt: str, temperature: float = 0.0, thinking: str | None = None
    ) -> ModelReply:
        return ModelReply(text=json.dumps({"action": "final", "reply": self.reply}, ensure_ascii=False))


def test_unexecuted_tool_claims_are_flagged_ungrounded(tmp_path: Path) -> None:
    app = _app(tmp_path, _HallucinatingModel("已经帮你启动了订单服务，状态正常。"))
    try:
        engine = app.copilot_engine
        sid = engine.create_session("hallucination guard")["session_id"]
        result = engine.send_message(sid, "帮我启动订单服务")
        assert result["tool_calls"] == []
        assert result["evidence"] == []
        assert result["verification"]["grounded"] is False
        assert result["verification"]["status"] == "ungrounded_claim"
        assert "未调用任何业务工具" in result["reply"]
        assert "正常" in result["reply"]  # original model text is retained with the explicit unverified warning
    finally:
        app.close()

    app2 = _app(tmp_path / "b", _HallucinatingModel("当前有订单服务和支付服务。"))
    try:
        engine2 = app2.copilot_engine
        sid2 = engine2.create_session("no evidence")["session_id"]
        result2 = engine2.send_message(sid2, "帮我查看当前有哪些服务")
        assert result2["verification"]["status"] == "ungrounded_no_tool"
        assert result2["verification"]["grounded"] is False
        assert "无法确认或执行" in result2["reply"]
    finally:
        app2.close()

    # Pure chit-chat / clarification without tools remains allowed.
    text, meta = guard_final_reply("你好，请问需要我帮你做什么？", [], user_message="你好")
    assert meta["grounded"] is True and meta["status"] == "no_tools"
    assert text == "你好，请问需要我帮你做什么？"


class _HealthJsonModel:
    def __init__(self) -> None:
        self.calls = 0

    def complete(
        self, *, system: str, prompt: str, temperature: float = 0.0, thinking: str | None = None
    ) -> ModelReply:
        self.calls += 1
        if self.calls == 1:
            return ModelReply(
                text=json.dumps({"action": "call_tool", "tool": "platform_health", "args": {}}, ensure_ascii=False)
            )
        return ModelReply(text=json.dumps({"action": "final", "reply": "平台健康检查已通过。"}, ensure_ascii=False))


def test_done_payload_contains_server_evidence_for_executed_tool(tmp_path: Path) -> None:
    app = _app(tmp_path, _HealthJsonModel())
    try:
        engine = app.copilot_engine
        sid = engine.create_session("evidence")["session_id"]
        result = engine.send_message(sid, "帮我查看平台健康状态")
        trace = result["tool_calls"][0]
        assert trace["tool"] == "platform_health"
        assert trace["ok"] is True and trace["executed"] is True
        assert trace["evidence"]["executed"] is True
        assert len(trace["evidence"]["args_digest"]) == 64
        assert len(trace["evidence"]["result_digest"]) == 64
        assert result["evidence"] == [trace["evidence"]]
        assert result["verification"]["status"] == "verified"
    finally:
        app.close()
