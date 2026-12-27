"""TDD：E6（BoundedExplorer 原生 Function Calling 与 MCP 工具名 <= 64 字符截断治理）。"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from jagent.pes.contracts import SideEffect, ToolResult, ToolSpec
from jagent.pes.harness.artifacts import ArtifactStore
from jagent.pes.harness.registry import ToolBundle, ToolRegistry
from jagent.pes.ports import ModelReply, ThinkingMode, ToolCall
from jagent.pes.providers import MAX_CAPABILITY_NAME_LEN, McpToolProvider, capability_name_for_tool
from jagent.pes.subagents.bounded.contracts import BoundedBudget, BoundedStatus, BoundedTask
from jagent.pes.subagents.bounded.runtime import BoundedExplorer


class _FakeFCModel:
    """实现 ToolCallingModelPort 的确定性探索模型桩。"""

    def __init__(self, replies: Sequence[ModelReply]) -> None:
        self._replies = list(replies)
        self.calls: list[dict[str, Any]] = []

    def complete(
        self,
        *,
        system: str,
        prompt: str,
        temperature: float = 0.0,
        thinking: ThinkingMode = "inherit",
    ) -> ModelReply:
        raise AssertionError("ToolCallingModelPort should use complete_messages")

    def complete_messages(
        self,
        *,
        messages: Sequence[Mapping[str, Any]],
        tools: Sequence[Mapping[str, Any]] | None = None,
        tool_choice: str | Mapping[str, Any] | None = None,
        temperature: float = 0.0,
        thinking: ThinkingMode = "inherit",
    ) -> ModelReply:
        self.calls.append(
            {
                "messages": [dict(m) for m in messages],
                "tools": [dict(t) for t in (tools or ())],
            }
        )
        return self._replies.pop(0)


def test_capability_name_for_tool_caps_length_and_avoids_collisions() -> None:
    short = capability_name_for_tool("amap.maps_geo")
    assert short == "amap_maps_geo"
    assert len(short) <= MAX_CAPABILITY_NAME_LEN

    prefix = "very_long_namespace_with_super_detailed_service_name_"
    t1 = f"mcp.{prefix}endpoint_alpha_v1_extra"
    t2 = f"mcp.{prefix}endpoint_beta_v2_extra"
    c1 = capability_name_for_tool(t1)
    c2 = capability_name_for_tool(t2)
    assert len(c1) <= 64
    assert len(c2) <= 64
    assert c1 != c2
    assert re.fullmatch(r"[a-zA-Z0-9_-]+", c1)
    assert re.fullmatch(r"[a-zA-Z0-9_-]+", c2)

    registry = ToolRegistry(
        [
            ToolBundle(
                ToolSpec(
                    name=t1,
                    version="1",
                    args_schema={"type": "object", "properties": {}},
                    side_effect=SideEffect.NONE,
                    readonly=True,
                ),
                lambda _args, _ws, _t: ToolResult(ok=True, data={"ok": True}),
            )
        ]
    )
    caps = McpToolProvider(registry, namespace="mcp").capabilities()
    assert len(caps) == 1
    assert len(caps[0].name) <= 64
    assert caps[0].tools == (t1,)


def test_bounded_explorer_uses_native_function_calling_and_preserves_reasoning(tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    ws.mkdir()
    (ws / "hello.txt").write_text("42", encoding="utf-8")

    registry = ToolRegistry(
        [
            ToolBundle(
                ToolSpec(
                    name="fs.read",
                    version="1",
                    description="读取文件",
                    args_schema={"type": "object", "properties": {"path": {"type": "string"}}, "required": ["path"]},
                    side_effect=SideEffect.NONE,
                    readonly=True,
                ),
                lambda args, root, _t: ToolResult(
                    ok=True, data={"content": (root / str(args["path"])).read_text(encoding="utf-8")}
                ),
            )
        ]
    )

    model = _FakeFCModel(
        [
            # 1. 未取证前直接 conclude 应被拒绝并反馈回模型
            ModelReply(
                text="",
                tool_calls=(ToolCall(id="c0", name="conclude", arguments=json.dumps({"answer": "guess"})),),
                tokens_in=10,
                tokens_out=5,
            ),
            # 2. 调用只读工具并携带 reasoning_content
            ModelReply(
                text="",
                reasoning_content="need to read hello.txt first",
                tool_calls=(ToolCall(id="c1", name="fs_read", arguments=json.dumps({"path": "hello.txt"})),),
                tokens_in=20,
                tokens_out=10,
            ),
            # 3. 拿到证据后通过 conclude 工具收敛
            ModelReply(
                text="",
                tool_calls=(
                    ToolCall(
                        id="c2",
                        name="conclude",
                        arguments=json.dumps({"answer": "文件内容是 42", "findings": {"value": "42"}, "gaps": []}),
                    ),
                ),
                tokens_in=30,
                tokens_out=15,
            ),
        ]
    )

    explorer = BoundedExplorer(model, registry, ArtifactStore(tmp_path / "art"), workspace=ws)
    res = explorer.run(
        BoundedTask(
            goal="读取 hello.txt 的内容",
            allowed_tools=("fs.read",),
            budget=BoundedBudget(max_iterations=5, max_tool_calls=4),
        )
    )
    assert res.status is BoundedStatus.COMPLETED
    assert res.answer == "文件内容是 42"
    assert res.findings == {"value": "42"}
    assert res.tool_calls == 1
    assert res.iterations == 3
    # 验证第二轮工具定义含 fs_read 与 conclude，且第三轮消息完整回传 reasoning_content 与 tool 结果
    tool_names = [t["function"]["name"] for t in model.calls[0]["tools"]]
    assert "fs_read" in tool_names and "conclude" in tool_names
    last_msgs = model.calls[2]["messages"]
    assert any(m.get("reasoning_content") == "need to read hello.txt first" for m in last_msgs)
    assert any(m.get("role") == "tool" and "42" in str(m.get("content")) for m in last_msgs)
