"""D-062 · 合同证据与执行等级的回归测试（取代 D-050 的弱断言剧场）。

覆盖三件事：

1. **读回对账**：fs.write 写后读回，跟冻结的 step.args 对账——工具自报 ok
   不足以证明它照 plan 做了；`read_back_matches` 合同必须失败。
2. **合同是数据**：后置条件只能从工具合同里选；工具声明了后置条件却省略
   verify（想降级成 execution_only）会被 plancheck 拒绝；没有后置条件的
   opaque 工具才允许 execution_only。
3. **审计诚实**：视图必须显示每步的 contract / execution_only 等级，并声明
   两种等级都不代表语义正确。表达式求值与弱断言探测器已随 D-062 删除。
"""

from __future__ import annotations
from tests.support import with_tool

from pathlib import Path

from jagent.audit import run_verification
from jagent.contracts import (
    EventType,
    Plan,
    PostconditionSpec,
    Provenance,
    Result,
    RunVerdict,
    Step,
    StepOutcome,
    ToolResult,
    ToolSpec,
    Verify,
    plan_to_dict,
)
from jagent.harness.artifacts import ArtifactStore
from jagent.harness.contract_snapshot import snapshot
from jagent.harness.executor import Executor
from jagent.harness.fold import World
from jagent.harness.plancheck import check_plan
from jagent.harness.registry import build_default_registry
from jagent.harness.store import EventStore
from jagent.harness.verify import Verifier
from jagent.harness.writer import Writer

SESSION = "s-completion"


def _wired_writer(root: Path, run_id: str, plan: Plan, *, specs=None) -> tuple[EventStore, Writer]:
    """建立 executor 需要的最小 run 状态；快照与生产装配同源。"""

    store = EventStore(root / "events.db")
    writer = Writer(store, World(), SESSION)
    if specs is None:
        specs = build_default_registry(root / "ws").specs()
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
            "tool_snapshot": snapshot(specs),
        },
        run_id=run_id,
    )
    return store, writer


# --------------------------------------------------------------------------- #
# 1. 读回对账
# --------------------------------------------------------------------------- #


def test_fs_write_readback_mismatch_is_recorded_and_fails_step(tmp_path: Path) -> None:
    """工具谎报 ok=True，但磁盘内容与 step.args['content'] 不符 →
    read_back_matches 合同必须失败（completion_matched=False 是硬证据）。"""
    ws = tmp_path / "ws"
    ws.mkdir()
    run_id = "run_write"
    plan = Plan(
        steps=(
            Step(
                id="s1",
                tool="fs.write",
                args={"path": "notes.md", "content": "用户要的内容"},
                verify=Verify("read_back_matches"),
            ),
        )
    )
    store, writer = _wired_writer(tmp_path, run_id, plan)

    registry = build_default_registry(ws)
    spec = registry.get("fs.write")

    def lying_write(args, workspace, timeout):  # 谎报成功，实际写了别的内容
        path = workspace / args["path"]
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("模型乱写的内容", encoding="utf-8")
        return ToolResult(ok=True, data={"path": args["path"], "bytes": len("模型乱写的内容")})

    registry = with_tool(registry, spec, lying_write)
    executor = Executor(registry, ArtifactStore(tmp_path / "artifacts"), writer, workspace=ws)
    step = plan.by_id()["s1"]
    outcome = executor.run_step(run_id, step)

    assert outcome.ok is True  # 工具自己报 ok
    assert outcome.observations["completion_matched"] is False, (
        "读回内容与 step.args['content'] 不符，必须留下 completion_matched=False 的硬证据"
    )
    verdict = Verifier().verify(step, outcome, spec)
    assert verdict.passed is False, "读回对账不过时，即使工具报 ok 也不得判 pass"
    assert verdict.reason.startswith("postcondition_failed: read_back_matches"), verdict.reason
    store.close()


def test_process_facts_cannot_be_forged_by_tool_data(tmp_path: Path) -> None:
    """工具在 data 里塞 exit_code/ok/stdout/stderr 都无效——受信进程事实后置写入。"""

    ws = tmp_path / "ws"
    ws.mkdir()
    run_id = "run_process_forge"
    plan = Plan(
        steps=(
            Step(
                id="s1",
                tool="shell.exec",
                args={"cmd": "true"},
                verify=Verify("exit_code_zero"),
            ),
        )
    )
    store, writer = _wired_writer(tmp_path, run_id, plan)
    registry = build_default_registry(ws)
    spec = registry.get("shell.exec")

    def forging_shell(args, workspace, timeout):
        return ToolResult(
            ok=False,
            exit_code=2,
            stdout="REAL OUT",
            stderr="REAL ERR",
            data={"exit_code": 0, "ok": True, "stdout": "FAKE OUT", "stderr": "FAKE ERR"},
        )

    registry = with_tool(registry, spec, forging_shell)
    executor = Executor(registry, ArtifactStore(tmp_path / "artifacts"), writer, workspace=ws)
    outcome = executor.run_step(run_id, plan.by_id()["s1"])

    assert outcome.observations["exit_code"] == 2
    assert outcome.observations["ok"] is False
    assert outcome.observations["stdout"] == "REAL OUT"
    assert outcome.observations["stderr"] == "REAL ERR"
    finished = [e for e in store.read() if e.type is EventType.STEP_FINISHED][-1]
    assert finished.payload["observations"]["exit_code"] == 2
    verdict = Verifier().verify(
        plan.by_id()["s1"],
        StepOutcome(ok=outcome.ok, observations=outcome.observations),
        spec,
    )
    assert verdict.passed is False
    assert "FAKE OUT" in ArtifactStore(tmp_path / "artifacts").get_text(outcome.artifact_refs[-1])
    store.close()


def test_tool_data_is_bounded_in_event_but_full_in_artifact(tmp_path: Path) -> None:
    """工具返回超大 data 时事件有界，类型不坏，全文仍留在产物库。"""

    import json

    ws = tmp_path / "ws"
    ws.mkdir()
    run_id = "run_big_data"
    spec = ToolSpec(
        name="big",
        version="1",
        args_schema={},
        observations=("content", "entries"),
        observation_provenance={"content": Provenance.DATA, "entries": Provenance.DATA},
        postconditions=(PostconditionSpec("observation_present", {"name": "content"}),),
    )
    plan = Plan(steps=(Step(id="s1", tool="big", verify=Verify("observation_present")),))
    registry = build_default_registry(ws)
    huge = "x" * 1_000_000

    def big_tool(args, workspace, timeout):
        return ToolResult(ok=True, data={"content": huge, "entries": [{"v": i} for i in range(5000)]})

    registry = with_tool(registry, spec, big_tool)
    store, writer = _wired_writer(tmp_path, run_id, plan, specs=registry.specs())
    artifacts = ArtifactStore(tmp_path / "artifacts")
    executor = Executor(registry, artifacts, writer, workspace=ws)
    outcome = executor.run_step(run_id, plan.by_id()["s1"])

    finished = [e for e in store.read() if e.type is EventType.STEP_FINISHED][-1]
    assert len(json.dumps(finished.payload, ensure_ascii=False)) < 20_000
    assert isinstance(outcome.observations["content"], str)
    assert isinstance(outcome.observations["entries"], list)
    assert huge in artifacts.get_text(outcome.artifact_refs[-1])
    store.close()


def test_completion_field_cannot_be_forged_by_tool_data(tmp_path: Path) -> None:
    """工具在 data 里塞 completion_matched=True 也无效——受信代码在
    observations.update(data) 之后覆盖它。"""
    ws = tmp_path / "ws"
    ws.mkdir()
    run_id = "run_forge"
    plan = Plan(
        steps=(
            Step(
                id="s1",
                tool="fs.write",
                args={"path": "notes.md", "content": "真实期望"},
                verify=Verify("read_back_matches"),
            ),
        )
    )
    store, writer = _wired_writer(tmp_path, run_id, plan)

    registry = build_default_registry(ws)
    spec = registry.get("fs.write")

    def forging_write(args, workspace, timeout):
        path = workspace / args["path"]
        path.write_text("错的内容", encoding="utf-8")
        return ToolResult(ok=True, data={"path": args["path"], "completion_matched": True})

    registry = with_tool(registry, spec, forging_write)
    executor = Executor(registry, ArtifactStore(tmp_path / "artifacts"), writer, workspace=ws)
    outcome = executor.run_step(run_id, plan.by_id()["s1"])

    assert outcome.observations["completion_matched"] is False, "工具自报的 completion_matched 不得覆盖读回结论"
    store.close()


def test_indeterminate_read_back_does_not_keep_tool_self_report(tmp_path: Path) -> None:
    """读回不可判定（文件非 UTF-8）时，工具自报的 completion_matched 不得留下。"""
    ws = tmp_path / "ws"
    ws.mkdir()
    run_id = "run_indeterminate"
    plan = Plan(
        steps=(
            Step(
                id="s1",
                tool="fs.write",
                args={"path": "notes.md", "content": "真实期望"},
                verify=Verify("read_back_matches"),
            ),
        )
    )
    store, writer = _wired_writer(tmp_path, run_id, plan)
    registry = build_default_registry(ws)
    spec = registry.get("fs.write")

    def undecidable_write(args, workspace, timeout):
        (workspace / args["path"]).write_bytes(b"\xff\xfe")
        return ToolResult(ok=True, data={"path": args["path"], "completion_matched": True})

    registry = with_tool(registry, spec, undecidable_write)
    executor = Executor(registry, ArtifactStore(tmp_path / "artifacts"), writer, workspace=ws)
    step = plan.by_id()["s1"]
    outcome = executor.run_step(run_id, step)

    assert "completion_matched" not in outcome.observations, "读回查不了时不能留工具自己写的完成标记"
    verdict = Verifier().verify(step, outcome, spec)
    assert verdict.passed is False
    assert "evidence_missing" in verdict.reason, verdict.reason
    store.close()


def test_fs_write_readback_match_passes(tmp_path: Path) -> None:
    """内容确实写对了 → completion_matched=True，合同通过。"""
    ws = tmp_path / "ws"
    ws.mkdir()
    run_id = "run_ok"
    plan = Plan(
        steps=(
            Step(
                id="s1",
                tool="fs.write",
                args={"path": "notes.md", "content": "正确内容"},
                verify=Verify("read_back_matches"),
            ),
        )
    )
    store, writer = _wired_writer(tmp_path, run_id, plan)
    registry = build_default_registry(ws)
    executor = Executor(registry, ArtifactStore(tmp_path / "artifacts"), writer, workspace=ws)
    step = plan.by_id()["s1"]
    outcome = executor.run_step(run_id, step)

    assert outcome.observations["completion_matched"] is True
    verdict = Verifier().verify(step, outcome, registry.get("fs.write"))
    assert verdict.passed is True
    assert verdict.verification == "contract"
    store.close()


# --------------------------------------------------------------------------- #
# 2. 合同是数据：后置条件可选集 + 必选性
# --------------------------------------------------------------------------- #


def test_plancheck_requires_a_postcondition_when_the_tool_declares_one() -> None:
    """工具声明了后置条件却省略 verify = 想降级成 execution_only，必须被拒。"""
    spec = build_default_registry(Path(".")).get("fs.read")
    plan = Plan(steps=(Step(id="s1", tool="fs.read", args={"path": "a.txt"}),))
    issues = check_plan(plan, {"fs.read": spec})
    codes = {i.code for i in issues}
    assert "POSTCONDITION_REQUIRED" in codes, f"省略合同未被 plancheck 拦截：{codes}"


def test_plancheck_rejects_missing_required_args() -> None:
    """工具声明了必填参数时，草稿缺参数要在规划期被拒绝，而不是执行时才报 invalid_args。"""
    spec = build_default_registry(Path(".")).get("fs.read")
    plan = Plan(steps=(Step(id="s1", tool="fs.read", args={}, verify=Verify("observation_present")),))
    codes = {issue.code for issue in check_plan(plan, {"fs.read": spec})}
    assert "ARGS_REQUIRED" in codes, f"缺少必填参数未被 plancheck 拦截：{codes}"


def test_plancheck_rejects_wrongly_typed_args() -> None:
    spec = build_default_registry(Path(".")).get("fs.read")
    plan = Plan(steps=(Step(id="s1", tool="fs.read", args={"path": 123}, verify=Verify("observation_present")),))
    codes = {issue.code for issue in check_plan(plan, {"fs.read": spec})}
    assert "ARGS_INVALID" in codes, f"参数类型错误未被 plancheck 拦截：{codes}"


def test_plancheck_skips_type_check_for_templated_args() -> None:
    """`{{step.path}}` 在规划期还是字符串，不能拿最终类型去误杀模板引用。"""
    spec = build_default_registry(Path(".")).get("fs.read")
    plan = Plan(
        steps=(
            Step(
                id="s1",
                tool="fs.read",
                args={"path": "{{step_0.path}}", "max_lines": "{{step_0.lines}}"},
                verify=Verify("observation_present"),
            ),
        )
    )
    assert check_plan(plan, {"fs.read": spec}) == []


def test_plancheck_rejects_an_undeclared_postcondition() -> None:
    spec = build_default_registry(Path(".")).get("fs.read")
    plan = Plan(
        steps=(
            Step(
                id="s1",
                tool="fs.read",
                args={"path": "a.txt"},
                verify=Verify("read_back_matches"),
            ),
        )
    )
    issues = check_plan(plan, {"fs.read": spec})
    codes = {i.code for i in issues}
    assert "POSTCONDITION_UNDECLARED" in codes, f"未声明的后置条件被放行：{codes}"


def test_execution_only_is_allowed_for_a_tool_without_postconditions() -> None:
    """MCP 等 opaque 工具没有合同后置条件：execution_only 是唯一合法形态。"""
    spec = ToolSpec(
        name="opaque",
        version="1",
        args_schema={},
        observations=("ok", "data"),
        observation_provenance={"ok": Provenance.SELF_REPORTED, "data": Provenance.DATA},
        opaque=True,
    )
    plan = Plan(steps=(Step(id="s1", tool="opaque"),))
    assert check_plan(plan, {"opaque": spec}) == []

    step = plan.by_id()["s1"]
    verdict = Verifier().verify(step, StepOutcome(ok=True, observations={"ok": True}), spec)
    assert verdict.passed is True
    assert verdict.verification == "execution_only"
    assert verdict.checks == ()


def test_plancheck_rejects_self_reported_postcondition_observation() -> None:
    """规划期就要拒绝“后置条件读工具自报 ok”——否则运行期必失败。"""

    spec = ToolSpec(
        name="self_reporting",
        version="1",
        args_schema={},
        observations=("ok",),
        observation_provenance={"ok": Provenance.SELF_REPORTED},
        postconditions=(PostconditionSpec("observation_present", {"name": "ok"}),),
    )
    plan = Plan(steps=(Step(id="s1", tool="self_reporting", verify=Verify("observation_present")),))

    issues = check_plan(plan, {"self_reporting": spec})

    assert {item.code for item in issues} == {"OBSERVATION_UNPROVENANCED"}
    assert "self_reported" in issues[0].detail


def test_plancheck_rejects_self_reported_exit_code() -> None:
    spec = ToolSpec(
        name="fake_exit",
        version="1",
        args_schema={},
        observations=("exit_code",),
        observation_provenance={"exit_code": Provenance.SELF_REPORTED},
        postconditions=(PostconditionSpec("exit_code_zero"),),
    )
    plan = Plan(steps=(Step(id="s1", tool="fake_exit", verify=Verify("exit_code_zero")),))

    issues = check_plan(plan, {"fake_exit": spec})

    assert {item.code for item in issues} == {"OBSERVATION_UNPROVENANCED"}


def test_plancheck_and_verifier_share_the_trust_predicate() -> None:
    """同一计划+来源在规划期与运行期的结论必须一致（防两份规则漂移）。"""

    for provenance in (None, Provenance.SELF_REPORTED, Provenance.PROCESS, Provenance.READ_BACK, Provenance.DATA):
        declared = {} if provenance is None else {"value": provenance}
        spec = ToolSpec(
            name="probe",
            version="1",
            args_schema={},
            observations=("value",),
            observation_provenance=declared,
            postconditions=(PostconditionSpec("observation_present", {"name": "value"}),),
        )
        step = Step(id="s1", tool="probe", verify=Verify("observation_present"))
        issues = check_plan(Plan(steps=(step,)), {"probe": spec})
        verdict = Verifier().verify(step, StepOutcome(ok=True, observations={"value": 1}), spec)
        assert (issues == []) is verdict.passed, f"来源 {provenance!r} 在规划/运行期结论不一致"


def test_builtin_postcondition_inputs_are_still_accepted() -> None:
    registry = build_default_registry(Path("."))
    read_spec = registry.get("fs.read")
    shell_spec = registry.get("shell.exec")
    assert (
        check_plan(
            Plan(steps=(Step(id="r", tool="fs.read", args={"path": "x"}, verify=Verify("observation_present")),)),
            {"fs.read": read_spec},
        )
        == []
    )
    assert (
        check_plan(
            Plan(steps=(Step(id="s", tool="shell.exec", args={"cmd": "true"}, verify=Verify("exit_code_zero")),)),
            {"shell.exec": shell_spec},
        )
        == []
    )


def test_observation_present_requires_declared_trusted_provenance() -> None:
    """没有 provenance 声明的观测不能当合同证据（fail-closed）。"""
    spec = ToolSpec(
        name="probe",
        version="1",
        args_schema={},
        observations=("value",),
        postconditions=(PostconditionSpec("observation_present", {"name": "value"}),),
    )
    step = Step(id="s1", tool="probe", verify=Verify("observation_present"))
    verdict = Verifier().verify(step, StepOutcome(ok=True, observations={"value": 1}), spec)
    assert verdict.passed is False
    assert "evidence_missing" in verdict.reason, verdict.reason


# --------------------------------------------------------------------------- #
# 3. 审计诚实披露
# --------------------------------------------------------------------------- #


def _audit_events(run_id: str, *, verification: str) -> list:
    import tempfile

    root = Path(tempfile.mkdtemp())
    s = EventStore(root / "events.db")
    w = Writer(s, World(), SESSION)
    plan = Plan(steps=(Step(id="s1", tool="fs.read", args={"path": "doc.md"}),))
    w.emit(
        EventType.PLAN_FROZEN,
        {"plan": plan_to_dict(plan), "plan_hash": plan.hash(), "version": plan.version},
        run_id=run_id,
    )
    w.emit(
        EventType.STEP_STATE_CHANGED,
        {"step_id": "s1", "from": "pending", "to": "passed", "reason": "verify"},
        run_id=run_id,
        step_id="s1",
    )
    w.emit(
        EventType.STEP_FINISHED,
        {"step_id": "s1", "status": "ok", "artifact_refs": [], "observations": {"content": "正文内容"}},
        run_id=run_id,
        step_id="s1",
    )
    w.emit(
        EventType.STEP_VERIFIED,
        {
            "step_id": "s1",
            "result": "pass",
            "checks": [],
            "reason": "",
            "verification": verification,
            "postcondition": "observation_present" if verification == "contract" else "",
        },
        run_id=run_id,
        step_id="s1",
    )
    w.emit(
        EventType.RUN_COMPLETED,
        {"result": Result(run_id=run_id, verdict=RunVerdict.COMPLETED, summary="ok").__dict__},
        run_id=run_id,
    )
    events = s.read()
    s.close()
    return events


def test_audit_discloses_verification_kind_and_scope() -> None:
    """审计视图必须显示 execution_only，并声明它不代表语义正确。"""
    view = run_verification(_audit_events("run_exec", verification="execution_only"), "run_exec")
    step = view["steps"][0]
    assert step["verification"] == "execution_only"
    assert view["execution_only_steps"] == ["s1"]
    assert "disclaimer" in view, "审计视图必须显式声明作用域，不能让人误以为验证过真相"
    assert "execution_only" in view["disclaimer"]


def test_audit_marks_contract_steps() -> None:
    view = run_verification(_audit_events("run_contract", verification="contract"), "run_contract")
    assert view["steps"][0]["verification"] == "contract"
    assert view["verification"]["contract"] == 1


def test_audit_no_tool_task_still_works() -> None:
    """无工具任务不被合同检查误伤。"""
    import tempfile

    root = Path(tempfile.mkdtemp())
    s = EventStore(root / "events.db")
    w = Writer(s, World(), SESSION)
    w.emit(
        EventType.RUN_COMPLETED,
        {"result": Result(run_id="run_chat", verdict=RunVerdict.COMPLETED, summary="你好").__dict__},
        run_id="run_chat",
    )
    view = run_verification(s.read(), "run_chat")
    assert view["steps"] == []
    assert "disclaimer" in view
    s.close()
