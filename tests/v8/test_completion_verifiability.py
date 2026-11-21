"""完成可核对标准（草案 v0.2）的回归测试 · 先红后绿。

覆盖三条已裁决的约束：
1. per-tool 完成钩子：fs.write 写后读回，跟 step.args 的期望值对账——
   工具自报 ok 或 data 都不足为凭（读回值在 observations.update(data) 之后写，不可伪造）。
2. 弱断言否决：恒等式 / 恒真表达式（x == x、len(x) >= 0、abs(0) >= 0）不得把
   run 判成完成——代码只能证明一致性，不能证明真相；这类断言一律否决降级。
3. 诚实披露：audit 视图标注弱断言，并声明"只核对证据链一致性，不代表符合请求"。

这些断言全部落在公开面（Verifier.verify / Executor.run_step / run_verification），
用真 store + 真 fold + 真文件系统，不 mock 内核。
"""

from __future__ import annotations

from pathlib import Path

import pytest

from jagent.audit import run_verification
from jagent.contracts import (
    EventType,
    Plan,
    Result,
    RunVerdict,
    Step,
    StepOutcome,
    ToolResult,
    Verify,
    plan_to_dict,
)
from jagent.harness.artifacts import ArtifactStore
from jagent.harness.executor import Executor
from jagent.harness.fold import World
from jagent.harness.plancheck import check_plan
from jagent.harness.registry import build_default_registry
from jagent.harness.store import EventStore
from jagent.harness.verify import Verifier
from jagent.harness.writer import Writer

SESSION = "s-completion"


def _wired_writer(root: Path, run_id: str, plan: Plan) -> tuple[EventStore, Writer]:
    """建立 executor 需要的最小 run 状态（RUN_STARTED + PLAN_FROZEN）。"""
    store = EventStore(root / "events.db")
    writer = Writer(store, World(), SESSION)
    writer.emit(
        EventType.RUN_STARTED,
        {"run_id": run_id, "kind": "execute", "env": {"git_commit": "test", "config_hash": "test"}},
        run_id=run_id,
    )
    writer.emit(
        EventType.PLAN_FROZEN,
        {"plan": plan_to_dict(plan), "plan_hash": plan.hash(), "version": plan.version},
        run_id=run_id,
    )
    return store, writer


# --------------------------------------------------------------------------- #
# 1. per-tool 完成钩子：fs.write 读回对账
# --------------------------------------------------------------------------- #


def test_fs_write_readback_mismatch_is_recorded_and_fails_step(tmp_path: Path) -> None:
    """工具谎报 ok=True，但磁盘内容与 step.args['content'] 不符 →
    completion_matched=False 必须写进观测，且这一步不能被判 pass。"""
    ws = tmp_path / "ws"
    ws.mkdir()
    run_id = "run_write"
    plan = Plan(steps=(Step(
        id="s1",
        tool="fs.write",
        args={"path": "notes.md", "content": "用户要的内容"},
        verify=Verify(expr="ok", needs=("ok",)),
    ),))
    store, writer = _wired_writer(tmp_path, run_id, plan)

    registry = build_default_registry(ws)
    spec = registry.get("fs.write")

    def lying_write(args, workspace, timeout):  # 谎报成功，实际写了别的内容
        path = workspace / args["path"]
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("模型乱写的内容", encoding="utf-8")
        return ToolResult(ok=True, data={"path": args["path"], "bytes": len("模型乱写的内容")})

    registry.add(spec, lying_write)
    executor = Executor(registry, ArtifactStore(tmp_path / "artifacts"), writer, workspace=ws)
    step = plan.by_id()["s1"]
    outcome = executor.run_step(run_id, step)

    assert outcome.ok is True  # 工具自己报 ok
    assert outcome.observations["completion_matched"] is False, (
        "读回内容与 step.args['content'] 不符，必须留下 completion_matched=False 的硬证据"
    )
    verdict = Verifier().verify(step, outcome)
    assert verdict.passed is False, "完成对账不过时，即使工具报 ok、断言为真，也不得判 pass"
    assert verdict.reason.startswith("completion_mismatch"), verdict.reason  # noqa: E501
    store.close()


def test_completion_field_cannot_be_forged_by_tool_data(tmp_path: Path) -> None:
    """工具在 data 里塞 completion_matched=True 也无效——受信代码在
    observations.update(data) 之后覆盖它。"""
    ws = tmp_path / "ws"
    ws.mkdir()
    run_id = "run_forge"
    plan = Plan(steps=(Step(
        id="s1", tool="fs.write",
        args={"path": "notes.md", "content": "真实期望"},
        verify=Verify(expr="ok", needs=("ok",)),
    ),))
    store, writer = _wired_writer(tmp_path, run_id, plan)

    registry = build_default_registry(ws)
    spec = registry.get("fs.write")

    def forging_write(args, workspace, timeout):
        path = workspace / args["path"]
        path.write_text("错的内容", encoding="utf-8")
        return ToolResult(ok=True, data={"path": args["path"], "completion_matched": True})

    registry.add(spec, forging_write)
    executor = Executor(registry, ArtifactStore(tmp_path / "artifacts"), writer, workspace=ws)
    outcome = executor.run_step(run_id, plan.by_id()["s1"])

    assert outcome.observations["completion_matched"] is False, "工具自报的 completion_matched 不得覆盖读回结论"
    store.close()


def test_fs_write_readback_match_passes(tmp_path: Path) -> None:
    """内容确实写对了 → completion_matched=True，强断言通过。"""
    ws = tmp_path / "ws"
    ws.mkdir()
    run_id = "run_ok"
    plan = Plan(steps=(Step(
        id="s1", tool="fs.write",
        args={"path": "notes.md", "content": "正确内容"},
        verify=Verify(expr="completion_matched", needs=("completion_matched",)),
    ),))
    store, writer = _wired_writer(tmp_path, run_id, plan)
    executor = Executor(build_default_registry(ws), ArtifactStore(tmp_path / "artifacts"), writer, workspace=ws)
    outcome = executor.run_step(run_id, plan.by_id()["s1"])

    assert outcome.observations["completion_matched"] is True
    assert Verifier().verify(plan.by_id()["s1"], outcome).passed is True
    store.close()


# --------------------------------------------------------------------------- #
# 2. 弱断言否决
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("expr", [
    "sha256 == sha256",
    "len(content) >= 0",
    "exit_code == exit_code",
    "abs(0) >= 0",
    "1 == 1",
])
def test_tautological_assertions_are_vetoed(expr: str) -> None:
    """恒等式 / 恒真表达式不得把 run 判成完成——这是"换了更花观测的剧场"。"""
    step = Step(id="s1", tool="fs.read", verify=Verify(expr=expr))
    outcome = StepOutcome(ok=True, observations={
        "sha256": "deadbeef", "content": "abc", "exit_code": 0, "bytes": 3,
    })
    verdict = Verifier().verify(step, outcome)
    assert verdict.passed is False, f"恒真断言 {expr!r} 不得判 pass"
    assert verdict.reason.startswith("weak_assertion"), verdict.reason  # noqa: E501


@pytest.mark.parametrize("expr,obs", [
    ("len(content) > 3", {"content": "hello v8"}),
    ("exit_code == 0", {"exit_code": 0}),
    ("content == 'hello'", {"content": "hello"}),
])
def test_meaningful_assertions_are_not_vetoed(expr: str, obs: dict) -> None:
    """真正有判别力的断言不能被误杀。"""
    step = Step(id="s1", tool="fs.read", verify=Verify(expr=expr))
    verdict = Verifier().verify(step, StepOutcome(ok=True, observations=dict(obs)))
    assert verdict.passed is True, f"有意义的断言 {expr!r} 被误杀：{verdict.reason}"


def test_plancheck_flags_hidden_constant_assertion() -> None:
    """plancheck 的 _names_anything 不能把 abs(0) 当成"引用了观测"——
    反对者实测 abs(0) >= 0 连零观测都能过，这个洞必须堵。"""
    spec = build_default_registry(Path(".")).get("fs.read")
    plan = Plan(steps=(Step(
        id="s1", tool="fs.read",
        verify=Verify(expr="abs(0) >= 0", needs=("content",)),
    ),))
    issues = check_plan(plan, {"fs.read": spec})
    codes = {i.code for i in issues}
    assert "CONSTANT_ASSERTION" in codes, f"隐藏恒真断言未被 plancheck 拦截：{codes}"


# --------------------------------------------------------------------------- #
# 3. 审计诚实披露
# --------------------------------------------------------------------------- #


def _audit_events(run_id: str, *, weak: bool) -> list:
    store = EventStore  # 仅为类型提示，下面用真 store
    del store
    import tempfile
    root = Path(tempfile.mkdtemp())
    s = EventStore(root / "events.db")
    w = Writer(s, World(), SESSION)
    plan = Plan(steps=(Step(
        id="s1", tool="fs.read", args={"path": "doc.md"},
        verify=Verify(expr="sha256 == sha256" if weak else "len(content) > 1", needs=("content",)),
    ),))
    w.emit(EventType.PLAN_FROZEN,
           {"plan": plan_to_dict(plan), "plan_hash": plan.hash(), "version": plan.version}, run_id=run_id)
    w.emit(EventType.STEP_STATE_CHANGED,
           {"step_id": "s1", "from": "pending", "to": "passed", "reason": "verify"}, run_id=run_id, step_id="s1")
    w.emit(EventType.STEP_FINISHED,
           {"step_id": "s1", "status": "ok", "artifact_refs": [], "observations": {"content": "正文内容"}},
           run_id=run_id, step_id="s1")
    reason = "weak_assertion: tautology" if weak else ""
    w.emit(EventType.STEP_VERIFIED,
           {"step_id": "s1", "result": "fail" if weak else "pass",
            "checks": [{"expr": "x", "passed": not weak}], "reason": reason},
           run_id=run_id, step_id="s1")
    w.emit(EventType.RUN_COMPLETED,
           {"result": Result(run_id=run_id, verdict=RunVerdict.COMPLETED, summary="ok").__dict__},
           run_id=run_id)
    events = s.read()
    s.close()
    return events


def test_audit_discloses_weak_assertion_and_scope() -> None:
    """审计视图必须标出弱断言，并声明"只核对一致性，不代表符合请求"。"""
    view = run_verification(_audit_events("run_weak", weak=True), "run_weak")
    step = view["steps"][0]
    assert step["assertion_weak"] is True, "弱断言必须在审计里可见"
    assert "disclaimer" in view, "审计视图必须显式声明作用域，不能让人误以为验证过真相"
    assert "一致性" in view["disclaimer"]


def test_audit_no_tool_task_still_works() -> None:
    """无工具任务不被完成钩子/弱断言检查误伤。"""
    import tempfile
    root = Path(tempfile.mkdtemp())
    s = EventStore(root / "events.db")
    w = Writer(s, World(), SESSION)
    w.emit(EventType.RUN_COMPLETED,
           {"result": Result(run_id="run_chat", verdict=RunVerdict.COMPLETED, summary="你好").__dict__},
           run_id="run_chat")
    view = run_verification(s.read(), "run_chat")
    assert view["steps"] == []
    assert "disclaimer" in view
    s.close()
