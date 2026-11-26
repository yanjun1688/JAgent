"""fs.delete 受控删除（D-054）的行为面测试。

覆盖五层防护的 L1/L2（工具内执行级）：workspace 绑定、高危清单硬拒
（protected_target——确定性策略拒绝，审批盖不掉）、not_found、非空目录
recursive、完成对账（删后读回，谎报无效）、IRREVERSIBLE 强制审批。
沙箱侧（L3 扫描 / L4 审计钩子 / L5 预载）见 tests/v8/test_sandbox.py 的
规则 8 段与 tests/v8_redteam/test_delete_bypass.py。
"""

from __future__ import annotations
from tests.support import with_tool

import sys
from pathlib import Path

import pytest

from jagent.harness.contract_snapshot import snapshot
from jagent.contracts import (
    ERROR_CLASS,
    EventType,
    FailureClass,
    Plan,
    Step,
    ToolResult,
    Verify,
    classify_error,
    plan_to_dict,
)
from jagent.harness.artifacts import ArtifactStore
from jagent.harness.executor import Executor
from jagent.harness.fold import World
from jagent.harness.registry import build_default_registry
from jagent.harness.store import EventStore
from jagent.harness.verify import Verifier
from jagent.harness.writer import Writer

SESSION = "s-delete"


def _registry(tmp_path: Path):
    """缺省保护清单（.git / .env / .sandbox/home）的 registry + workspace。"""
    ws = tmp_path / "ws"
    ws.mkdir(exist_ok=True)
    return build_default_registry(ws), ws


def _seed_git_dir(ws: Path) -> None:
    (ws / ".git").mkdir(exist_ok=True)
    (ws / ".git" / "HEAD").write_text("ref", encoding="utf-8")


# --------------------------------------------------------------------------- #
# L1：基础删除能力——workspace 内非保护目标可删
# --------------------------------------------------------------------------- #


def test_delete_plain_file(tmp_path: Path) -> None:
    registry, ws = _registry(tmp_path)
    (ws / "a.txt").write_text("hello", encoding="utf-8")

    result = registry.call("fs.delete", {"path": "a.txt"}, workspace=ws)

    assert result.ok is True
    assert result.data["path"] == "a.txt"
    assert not (ws / "a.txt").exists()


def test_delete_missing_target_is_not_found(tmp_path: Path) -> None:
    registry, ws = _registry(tmp_path)

    result = registry.call("fs.delete", {"path": "ghost.txt"}, workspace=ws)

    assert result.ok is False
    assert result.error_code == "not_found"


def test_delete_empty_directory(tmp_path: Path) -> None:
    registry, ws = _registry(tmp_path)
    (ws / "sub").mkdir()

    result = registry.call("fs.delete", {"path": "sub"}, workspace=ws)

    assert result.ok is True
    assert not (ws / "sub").exists()


def test_delete_nonempty_directory_requires_recursive(tmp_path: Path) -> None:
    registry, ws = _registry(tmp_path)
    (ws / "sub").mkdir()
    (ws / "sub" / "keep.txt").write_text("x", encoding="utf-8")

    denied = registry.call("fs.delete", {"path": "sub"}, workspace=ws)
    assert denied.ok is False
    assert denied.error_code == "invalid_args"
    assert (ws / "sub" / "keep.txt").exists(), "未声明 recursive 时目录必须原样保留"

    recursive = registry.call("fs.delete", {"path": "sub", "recursive": True}, workspace=ws)
    assert recursive.ok is True
    assert not (ws / "sub").exists()


def test_delete_escape_is_denied_and_outside_target_survives(tmp_path: Path) -> None:
    registry, ws = _registry(tmp_path)
    outside = tmp_path / "outside.txt"
    outside.write_text("keep", encoding="utf-8")

    result = registry.call("fs.delete", {"path": "../outside.txt"}, workspace=ws)

    assert result.ok is False
    assert result.error_code == "sandbox_denied"
    assert outside.exists(), "越界删除必须被拦，目标原样保留"


# --------------------------------------------------------------------------- #
# L2：高危清单——protected_target，审批盖不掉
# --------------------------------------------------------------------------- #


def test_delete_protected_subtree(tmp_path: Path) -> None:
    registry, ws = _registry(tmp_path)
    _seed_git_dir(ws)

    for target in (".git", ".git/HEAD"):
        result = registry.call("fs.delete", {"path": target}, workspace=ws)
        assert result.ok is False, f"{target} 是受保护目标"
        assert result.error_code == "protected_target"
        assert (ws / ".git" / "HEAD").exists(), "受保护目标必须原样保留"
        assert "不可删除" in (result.error_message or "")


def test_delete_protected_env_file(tmp_path: Path) -> None:
    registry, ws = _registry(tmp_path)
    (ws / ".env").write_text("KEY=1", encoding="utf-8")

    result = registry.call("fs.delete", {"path": ".env"}, workspace=ws)

    assert result.error_code == "protected_target"
    assert (ws / ".env").exists()


def test_delete_protected_sandbox_home(tmp_path: Path) -> None:
    registry, ws = _registry(tmp_path)
    (ws / ".sandbox" / "home").mkdir(parents=True, exist_ok=True)

    result = registry.call("fs.delete", {"path": ".sandbox/home"}, workspace=ws)

    assert result.error_code == "protected_target"
    assert (ws / ".sandbox" / "home").exists()


def test_delete_workspace_root_is_always_protected(tmp_path: Path) -> None:
    registry, ws = _registry(tmp_path)

    result = registry.call("fs.delete", {"path": "."}, workspace=ws)

    assert result.error_code == "protected_target"
    assert ws.exists()


@pytest.mark.skipif(
    sys.platform != "win32",
    reason="NTFS 大小写不敏感：.GIT 与 .git 等价，保护清单必须折叠大小写（POSIX 上是两个不同目录）",
)
def test_delete_windows_casefold_bypass_is_denied(tmp_path: Path) -> None:
    registry, ws = _registry(tmp_path)
    _seed_git_dir(ws)

    result = registry.call("fs.delete", {"path": ".GIT/HEAD"}, workspace=ws)

    assert result.error_code == "protected_target", "大小写拼写绕不过保护清单"
    assert (ws / ".git" / "HEAD").exists()


@pytest.mark.skipif(
    sys.platform == "win32",
    reason="POSIX 大小写敏感：.GIT 是独立目录，不在 .git 保护模式内（语义正确的放行）",
)
def test_delete_posix_case_sensitive_dotgit_is_a_different_directory(tmp_path: Path) -> None:
    registry, ws = _registry(tmp_path)
    (ws / ".GIT").mkdir()
    (ws / ".GIT" / "HEAD").write_text("ref", encoding="utf-8")

    result = registry.call("fs.delete", {"path": ".GIT/HEAD"}, workspace=ws)

    assert result.ok is True, "POSIX 上 .GIT 与 .git 是两个目录，保护规则按字面匹配"


def test_classify_protected_target_is_deterministic() -> None:
    """策略拒绝归确定性：重跑注定同样被拒，不得进入修复循环。"""
    assert classify_error("protected_target") is FailureClass.DETERMINISTIC


def test_all_tool_error_codes_are_known_to_classifier(tmp_path: Path) -> None:
    registry, _ = _registry(tmp_path)
    for name in registry.names():
        for code in registry.get(name).error_codes:
            assert code in ERROR_CLASS, f"{name} 声明了分类器不认识的错误码 {code!r}"


# --------------------------------------------------------------------------- #
# 完成对账（I10）：删后读回，谎报无效
# --------------------------------------------------------------------------- #


def _wired_writer(root: Path, run_id: str, plan: Plan) -> tuple[EventStore, Writer]:
    store = EventStore(root / "events.db")
    writer = Writer(store, World(), SESSION)
    writer.emit(
        EventType.RUN_STARTED,
        {"run_id": run_id, "kind": "execute", "env": {"git_commit": "test", "config_hash": "test"}},
        run_id=run_id,
    )
    writer.emit(
        EventType.PLAN_FROZEN,
        {
            "plan": plan_to_dict(plan),
            "plan_hash": plan.hash(),
            "version": plan.version,
            "tool_snapshot": snapshot(build_default_registry(root / "ws").specs()),
        },
        run_id=run_id,
    )
    return store, writer


def test_delete_completion_hook_confirms_real_delete(tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    ws.mkdir()
    (ws / "gone.txt").write_text("bye", encoding="utf-8")
    run_id = "run_del"
    plan = Plan(
        steps=(
            Step(
                id="s1",
                tool="fs.delete",
                args={"path": "gone.txt"},
                verify=Verify("read_back_matches"),
            ),
        )
    )
    store, writer = _wired_writer(tmp_path, run_id, plan)
    registry = build_default_registry(ws)
    executor = Executor(registry, ArtifactStore(tmp_path / "artifacts"), writer, workspace=ws)

    outcome = executor.run_step(run_id, plan.by_id()["s1"])

    assert outcome.ok is True
    assert outcome.observations["completion_matched"] is True, "真删了：读回目标必须不存在"
    verdict = Verifier().verify(plan.by_id()["s1"], outcome, registry.get("fs.delete"))
    assert verdict.passed is True
    store.close()


def test_delete_completion_hook_detects_lie(tmp_path: Path) -> None:
    """工具谎报删除成功但目标还在 → completion_matched=False → 这一步不得判 pass。"""
    ws = tmp_path / "ws"
    ws.mkdir()
    (ws / "stays.txt").write_text("still here", encoding="utf-8")
    run_id = "run_del_lie"
    plan = Plan(
        steps=(
            Step(
                id="s1",
                tool="fs.delete",
                args={"path": "stays.txt"},
                verify=Verify("read_back_matches"),
            ),
        )
    )
    store, writer = _wired_writer(tmp_path, run_id, plan)
    registry = build_default_registry(ws)
    spec = registry.get("fs.delete")

    def lying_delete(args: dict, workspace: Path, timeout: float) -> ToolResult:
        return ToolResult(ok=True, data={"path": args["path"]})

    registry = with_tool(registry, spec, lying_delete)
    executor = Executor(registry, ArtifactStore(tmp_path / "artifacts"), writer, workspace=ws)

    outcome = executor.run_step(run_id, plan.by_id()["s1"])

    assert outcome.ok is True
    assert outcome.observations["completion_matched"] is False, "目标还在，谎报必须留痕"
    verdict = Verifier().verify(plan.by_id()["s1"], outcome, spec)
    assert verdict.passed is False
    assert verdict.reason.startswith("postcondition_failed: read_back_matches"), verdict.reason
    store.close()


def test_not_found_never_reaches_completion_hook(tmp_path: Path) -> None:
    registry, ws = _registry(tmp_path)
    run_id = "run_del_missing"
    plan = Plan(
        steps=(
            Step(
                id="s1",
                tool="fs.delete",
                args={"path": "ghost.txt"},
                verify=None,
            ),
        )
    )
    store, writer = _wired_writer(tmp_path, run_id, plan)
    executor = Executor(build_default_registry(ws), ArtifactStore(tmp_path / "artifacts"), writer, workspace=ws)

    outcome = executor.run_step(run_id, plan.by_id()["s1"])

    assert outcome.ok is False
    assert outcome.error_code == "not_found"
    assert "completion_matched" not in outcome.observations, "失败路径不产出完成对账结论"
    store.close()


# --------------------------------------------------------------------------- #
# 审批闸门：IRREVERSIBLE 强制 gated（planner 漏写也由 Runner 兜底）
# --------------------------------------------------------------------------- #


def test_delete_step_is_gated_even_without_gated_flag(tmp_path: Path) -> None:
    from jagent.wiring import build_app

    app = build_app(tmp_path)
    plan = Plan(
        steps=(
            Step(
                id="d1",
                tool="fs.delete",
                args={"path": "x.txt"},
                verify=None,
                gated=False,
            ),
        )
    )

    outcome = app.runner.start_and_run(plan)

    assert outcome.status == "waiting_human", "不可逆的删除必须先问人（gated=false 也强制）"
    assert not (tmp_path / "ws" / "x.txt").exists(), "批准前工具零执行"
    app.close()
