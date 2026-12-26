"""TDD：CodeRunner 原生 Function Calling（ToolCallingModelPort + 沙箱工具集 + 多轮 messages）。"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import httpx

from jagent.pes.harness.artifacts import ArtifactStore
from jagent.pes.model import OpenAICompatibleModel, ScriptedModel
from jagent.pes.ports import ModelReply, ToolCall
from jagent.pes.subagents.coderunner import CodeRunner, CodeRunStatus, CodeRunTask, LocalEphemeralEnv
from jagent.pes.subagents.coderunner.contracts import TaskBudget


def test_openai_model_complete_messages_parses_tool_calls_and_reasoning_content() -> None:
    seen: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(json.loads(request.content.decode("utf-8")))
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "message": {
                            "role": "assistant",
                            "content": None,
                            "reasoning_content": "think...",
                            "tool_calls": [
                                {
                                    "id": "call_1",
                                    "type": "function",
                                    "function": {
                                        "name": "run_python",
                                        "arguments": '{"script_path":"main.py","code":"print(1)"}',
                                    },
                                }
                            ],
                        }
                    }
                ],
                "usage": {"prompt_tokens": 100, "completion_tokens": 20, "prompt_cache_hit_tokens": 64},
            },
        )

    model = OpenAICompatibleModel(
        base_url="https://api.deepseek.com",
        api_key="sk-test",
        model="deepseek-flash",
        transport=httpx.MockTransport(handler),
    )
    reply = model.complete_messages(
        messages=[{"role": "system", "content": "sys"}, {"role": "user", "content": "hi"}],
        tools=[{"type": "function", "function": {"name": "run_python", "parameters": {"type": "object"}}}],
    )
    assert reply.tool_calls == (
        ToolCall(id="call_1", name="run_python", arguments='{"script_path":"main.py","code":"print(1)"}'),
    )
    assert reply.reasoning_content == "think..."
    assert reply.tokens_cached == 64
    assert seen[0]["tools"][0]["function"]["name"] == "run_python"
    assert len(seen[0]["messages"]) == 2


def test_coderunner_native_function_calling_multi_turn_and_reasoning_passthrough(tmp_path: Path) -> None:
    artifacts = ArtifactStore(tmp_path / "artifacts")
    sandboxes = tmp_path / "sb"
    model = ScriptedModel(
        [
            # Turn 1: 同一轮并发调用 list_files + read_file
            ModelReply(
                text="",
                reasoning_content="step 1",
                tool_calls=(
                    ToolCall(id="c1", name="list_files", arguments="{}"),
                    ToolCall(id="c2", name="read_file", arguments='{"path":"inputs/inputs.json"}'),
                ),
            ),
            # Turn 2: 写 helper.py 再运行 main.py
            ModelReply(
                text="",
                tool_calls=(
                    ToolCall(
                        id="c3",
                        name="write_file",
                        arguments=json.dumps({"path": "helper.py", "content": "def add(a, b):\n    return a + b\n"}),
                    ),
                    ToolCall(
                        id="c4",
                        name="run_python",
                        arguments=json.dumps(
                            {
                                "script_path": "main.py",
                                "code": (
                                    "import json\nfrom pathlib import Path\nfrom helper import add\n"
                                    "data = json.loads(Path('inputs/inputs.json').read_text(encoding='utf-8'))\n"
                                    "Path('outputs').mkdir(exist_ok=True)\n"
                                    "Path('outputs/result.json').write_text("
                                    "json.dumps({'sum': add(data['a'], data['b'])}), encoding='utf-8')\n"
                                ),
                            }
                        ),
                    ),
                ),
            ),
            # Turn 3: 显式 finish
            ModelReply(
                text="",
                tool_calls=(ToolCall(id="c5", name="finish", arguments='{"answer":"done"}'),),
            ),
        ]
    )
    runner = CodeRunner(model, artifacts, env_factory=lambda: LocalEphemeralEnv(base_dir=sandboxes))
    res = runner.run(CodeRunTask(goal="计算 a+b", inputs={"a": 19, "b": 23}))

    assert res.status is CodeRunStatus.COMPLETED, res
    assert res.output_data == {"sum": 42}
    assert res.answer == "done"
    assert len(model.message_calls) == 3

    turn2_messages = model.message_calls[1][0]
    # system, user, assistant(c1,c2), tool(c1), tool(c2)
    assistant_msg = turn2_messages[2]
    assert assistant_msg["role"] == "assistant"
    assert assistant_msg["reasoning_content"] == "step 1"
    assert [tc["id"] for tc in assistant_msg["tool_calls"]] == ["c1", "c2"]
    assert turn2_messages[3]["role"] == "tool" and turn2_messages[3]["tool_call_id"] == "c1"
    assert turn2_messages[4]["role"] == "tool" and turn2_messages[4]["tool_call_id"] == "c2"
    assert "19" in turn2_messages[4]["content"]


def test_coderunner_function_calling_guards_reserved_paths_invalid_json_and_early_finish(tmp_path: Path) -> None:
    artifacts = ArtifactStore(tmp_path / "artifacts")
    sandboxes = tmp_path / "sb"
    model = ScriptedModel(
        [
            ModelReply(
                text="",
                tool_calls=(
                    ToolCall(id="c1", name="write_file", arguments='{"path":"inputs/evil.py","content":"x=1"}'),
                    ToolCall(id="c2", name="run_python", arguments="{bad json"),
                    ToolCall(id="c3", name="finish", arguments='{"answer":"too early"}'),
                ),
            ),
            ModelReply(
                text="",
                tool_calls=(
                    ToolCall(
                        id="c4",
                        name="run_python",
                        arguments=json.dumps(
                            {
                                "script_path": "main.py",
                                "code": "from pathlib import Path\nPath('outputs').mkdir(exist_ok=True)\nPath('outputs/result.json').write_text('{\"ok\":true}', encoding='utf-8')\n",
                                "final": True,
                                "answer": "ok",
                            }
                        ),
                    ),
                ),
            ),
        ]
    )
    runner = CodeRunner(model, artifacts, env_factory=lambda: LocalEphemeralEnv(base_dir=sandboxes))
    res = runner.run(CodeRunTask(goal="生成结果"))

    assert res.status is CodeRunStatus.COMPLETED, res
    assert res.answer == "ok"
    assert res.output_data == {"ok": True}
    turn2_msgs = model.message_calls[1][0]
    assert "保留" in turn2_msgs[3]["content"] or "reserved" in turn2_msgs[3]["content"].lower()
    assert "JSON" in turn2_msgs[4]["content"]
    assert "exit_code == 0" in turn2_msgs[5]["content"]


def test_coderunner_function_calling_respects_budget_and_path_escape(tmp_path: Path) -> None:
    artifacts = ArtifactStore(tmp_path / "artifacts")
    sandboxes = tmp_path / "sb"
    model = ScriptedModel(
        [
            ModelReply(
                text="",
                tool_calls=(
                    ToolCall(id="c1", name="read_file", arguments='{"path":"../../secret.txt"}'),
                    ToolCall(id="c2", name="run_python", arguments='{"script_path":"a.py","code":"print(1)"}'),
                    ToolCall(id="c3", name="run_python", arguments='{"script_path":"b.py","code":"print(2)"}'),
                ),
            )
        ]
    )
    runner = CodeRunner(model, artifacts, env_factory=lambda: LocalEphemeralEnv(base_dir=sandboxes))
    res = runner.run(CodeRunTask(goal="越权与预算测试", budget=TaskBudget(max_execs=1)))
    assert res.status is CodeRunStatus.UNRESOLVED
    assert res.unresolved == ("budget_exhausted:max_execs",)
