"""E2 TDD：长任务工程加固（合作式取消传播 + subagents.toml 外置预算）。"""

from __future__ import annotations

import json
import threading
import time
from pathlib import Path
from typing import Any

import pytest

from jagent.pes.config import ConfigError, load_config
from jagent.pes.contracts import EventType
from jagent.pes.harness.artifacts import ArtifactStore
from jagent.pes.harness.cancellation import bind_cancel_event, current_cancel_event, is_cancelled
from jagent.pes.harness.registry import build_tool_registry
from jagent.pes.model import ScriptedModel
from jagent.pes.pipeline import RequestSpec
from jagent.pes.ports import ModelReply
from jagent.pes.subagents.bounded import (
    BoundedExplorer,
    BoundedStatus,
    BoundedTask,
)
from jagent.pes.subagents.coderunner import (
    CodeRunner,
    CodeRunStatus,
    CodeRunTask,
    LocalEphemeralEnv,
)
from jagent.pes.wiring import build_pes


def _sandbox_dirs(base: Path) -> list[Path]:
    if not base.exists():
        return []
    return [p for p in base.iterdir() if p.is_dir()]


def test_local_ephemeral_env_cancels_long_running_python_subprocess_promptly(tmp_path: Path) -> None:
    sandboxes = tmp_path / "sandboxes"
    env = LocalEphemeralEnv(base_dir=sandboxes)
    try:
        env.write_file("slow.py", "import time\nprint('started', flush=True)\ntime.sleep(30)\n")
        cancel = threading.Event()
        timer = threading.Timer(0.2, cancel.set)
        timer.start()
        t0 = time.monotonic()
        try:
            obs = env.run_python("slow.py", timeout_s=30.0, cancel=cancel)
        finally:
            timer.cancel()
        elapsed = time.monotonic() - t0
        assert elapsed < 3.0, f"取消响应过慢: {elapsed:.2f}s"
        assert obs.exit_code != 0
    finally:
        env.destroy()
    assert _sandbox_dirs(sandboxes) == []


def test_coderunner_cancels_mid_subprocess_and_destroys_sandbox(tmp_path: Path) -> None:
    sandboxes = tmp_path / "sandboxes"
    artifacts = ArtifactStore(tmp_path / "artifacts")
    marker = tmp_path / "started.flag"
    code = (
        "import time\n"
        "from pathlib import Path\n"
        f"Path({repr(str(marker))}).write_text('1', encoding='utf-8')\n"
        "time.sleep(30)\n"
    )
    model = ScriptedModel(
        [
            {
                "action": "run",
                "script_path": "slow.py",
                "code": code,
                "final": True,
                "answer": "should not finish",
            }
        ]
    )
    runner = CodeRunner(model, artifacts, env_factory=lambda: LocalEphemeralEnv(base_dir=sandboxes))
    cancel = threading.Event()
    holder: dict[str, Any] = {}

    def _run() -> None:
        with bind_cancel_event(cancel):
            holder["result"] = runner.run(CodeRunTask(goal="长耗时计算"))

    assert current_cancel_event() is None
    assert is_cancelled() is False

    thread = threading.Thread(target=_run, daemon=True)
    thread.start()
    deadline = time.monotonic() + 10.0
    while not marker.exists() and time.monotonic() < deadline:
        time.sleep(0.05)
    assert marker.exists(), "子进程未启动"

    t0 = time.monotonic()
    cancel.set()
    thread.join(timeout=5.0)
    elapsed = time.monotonic() - t0

    assert not thread.is_alive(), "CodeRunner 未在取消后及时退出"
    assert elapsed < 3.0, f"CodeRunner 取消耗时过长: {elapsed:.2f}s"
    result = holder["result"]
    assert result.status is CodeRunStatus.UNRESOLVED
    assert "cancelled" in result.unresolved
    assert _sandbox_dirs(sandboxes) == []


def test_bounded_explorer_cancels_between_turns(tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    ws.mkdir(parents=True)
    (ws / "a.txt").write_text("hello", encoding="utf-8")
    registry = build_tool_registry(ws)
    artifacts = ArtifactStore(tmp_path / "artifacts")
    cancel = threading.Event()

    class _CancellingOnSecondCallModel:
        def __init__(self) -> None:
            self.calls = 0

        def complete(self, *, system: str, prompt: str, **kwargs: Any) -> ModelReply:
            self.calls += 1
            if self.calls == 1:
                return ModelReply(
                    text=json.dumps(
                        {"action": "call", "calls": [{"tool": "fs.list", "args": {"path": "."}}]}
                    )
                )
            cancel.set()
            return ModelReply(
                text=json.dumps(
                    {"action": "call", "calls": [{"tool": "fs.read", "args": {"path": "a.txt"}}]}
                )
            )

    model = _CancellingOnSecondCallModel()
    explorer = BoundedExplorer(model, registry, artifacts, workspace=ws)
    with bind_cancel_event(cancel):
        result = explorer.run(BoundedTask(goal="探索目录"))

    assert result.status is BoundedStatus.UNRESOLVED
    assert "cancelled" in result.unresolved


def test_pes_pipeline_cancel_propagates_into_coderunner_without_replan(tmp_path: Path) -> None:
    marker = tmp_path / "pes_coderunner_started.flag"
    plan = {
        "kind": "plan",
        "rationale": "直接运行 code_runner（测试阶段配置免审批或手动审批后运行）",
        "tasks": [
            {
                "key": "t1",
                "capability": "code_runner",
                "args": {"goal": "执行长耗时脚本"},
                "depends_on": [],
            }
        ],
    }
    slow_code = (
        "import time\n"
        "from pathlib import Path\n"
        f"Path({repr(str(marker))}).write_text('1', encoding='utf-8')\n"
        "time.sleep(30)\n"
    )
    coderunner_action = {
        "action": "run",
        "script_path": "slow.py",
        "code": slow_code,
        "final": True,
        "answer": "unreachable",
    }

    app = build_pes(
        tmp_path,
        model=ScriptedModel([plan, coderunner_action]),
        with_mcp=False,
    )
    try:
        # 让 code_runner 免审批直接进入执行（或测试执行中取消）
        object.__setattr__(
            app.pipeline.deps.config.budget,
            "auto_approve_tools",
            ("subagent.code_runner",),
        )
        outcome: dict[str, Any] = {}

        def _run() -> None:
            outcome["res"] = app.pipeline.handle(RequestSpec(text="运行耗时脚本", session_id="s_e2_cancel"))

        thread = threading.Thread(target=_run, daemon=True)
        thread.start()

        deadline = time.monotonic() + 10.0
        while not marker.exists() and time.monotonic() < deadline:
            time.sleep(0.05)
        assert marker.exists(), "PES 下的 code_runner 子进程未启动"

        request_id = next(iter(app.pipeline.deps.cancel_events))
        t0 = time.monotonic()
        app.pipeline.cancel(request_id, "user cancelled mid-subprocess")
        thread.join(timeout=5.0)
        elapsed = time.monotonic() - t0

        assert not thread.is_alive(), "PES 取消未及时中止 code_runner"
        assert elapsed < 3.0, f"PES 取消耗时过长: {elapsed:.2f}s"

        events = app.store.read(run_id=request_id)
        types = [e.type for e in events]
        assert EventType.CANCEL_REQUESTED in types, types
        assert types[-1] is EventType.RUN_CANCELLED, types
        assert EventType.FAILURE_CLASSIFIED not in types, f"取消不应触发 FAILURE_CLASSIFIED: {types}"
        assert not any("replan" in t.value for t in types), f"取消不应触发 replan: {types}"
        exec_finished = [
            e for e in events if e.type is EventType.STAGE_FINISHED and e.payload.get("stage") == "executing"
        ]
        assert len(exec_finished) == 1 and exec_finished[0].payload.get("ok") is False, exec_finished
        assert not any(e.payload.get("stage") == "summarizing" for e in events), events
    finally:
        app.close()


def test_subagents_toml_loads_and_validates_fail_closed(tmp_path: Path) -> None:
    src_cfg = Path(__file__).resolve().parents[2] / "src" / "jagent" / "pes" / "config"
    cfg_dir = tmp_path / "cfg"
    cfg_dir.mkdir()
    for fname in ("budget.toml", "protect.toml", "mcp.toml", "redact.toml", "rules.toml", "subagents.toml"):
        (cfg_dir / fname).write_text((src_cfg / fname).read_text(encoding="utf-8"), encoding="utf-8")

    cfg = load_config(cfg_dir)
    assert cfg.coderunner_budget.max_turns >= 1
    assert cfg.bounded_budget.max_iterations >= 1

    # 篡改 subagents.toml 非法字段必须 Fail-Closed 抛 ConfigError
    bad_toml = (cfg_dir / "subagents.toml").read_text(encoding="utf-8").replace("max_turns = 10", "max_turns = 0")
    (cfg_dir / "subagents.toml").write_text(bad_toml, encoding="utf-8")
    with pytest.raises(ConfigError):
        load_config(cfg_dir)

    # 删除 subagents.toml 必须 Fail-Closed 抛 ConfigError
    (cfg_dir / "subagents.toml").unlink()
    with pytest.raises(ConfigError):
        load_config(cfg_dir)
