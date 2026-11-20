r"""第二轮评审 · 一致性/可观测性缺陷复现。

对应 RVW-33…RVW-45：审计/指标口径、grounds 装饰性、classify 重复、wiring
静默降级、config hash 不稳定、evidence 空值口径、wall_s 含人工等待、日志脱敏。
"""

from __future__ import annotations

from jagent.wiring import BuildOptions
import ast
import builtins
import shutil
import warnings
from pathlib import Path

import pytest

from jagent.app import runner as runner_module
from jagent.app.report_delivery import build_run_delivery
from jagent.audit import run_verification
from jagent.config import CONFIG_ROOT, load_config
from jagent.contracts import (
    EventType,
    EvidenceBundle,
    EvidenceItem,
    EvidenceReq,
    Plan,
    Regime,
    Result,
    RunVerdict,
    Step,
)
from jagent.evidence import missing
from jagent.harness.artifacts import ArtifactStore
from jagent.harness.classify import classify as unused_classify
from jagent.harness.fold import RunState, StepState
from jagent.harness.observability import ObservationModel
from jagent.metrics import run_metrics
from jagent.ports import ModelReply
from jagent.wiring import build_app

from .conftest import raw_event, start_run


# --------------------------------------------------------------------------- #
# RVW-33 / RVW-34 illegal 转移被审计与指标计入
# --------------------------------------------------------------------------- #


def _illegal_transition_events(harness):
    plan = Plan(steps=(Step(id="s1", tool="probe"),))
    start_run(harness.writer, "r_illegal", plan=plan)
    harness.writer.emit(
        EventType.STEP_STATE_CHANGED,
        {"step_id": "s1", "from": "pending", "to": "passed", "reason": "forged", "illegal": True},
        run_id="r_illegal", step_id="s1",
    )
    return harness.events()


@pytest.mark.known_bug(
    id="RVW-33",
    reason="audit 的 STEP_STATE_CHANGED 分支不看 illegal，被拒的目标状态成了审计视图里的『最终状态』",
)
def test_audit_ignores_illegal_step_transitions(harness) -> None:
    view = run_verification(_illegal_transition_events(harness), "r_illegal")

    assert view["steps"][0]["status"] != "passed", (
        "一条 illegal=True 的 pending→passed 被审计当成真实终态"
    )


@pytest.mark.known_bug(
    id="RVW-34",
    reason="run_metrics 直接累加 payload['to']，illegal=True 的拒绝目标被计入 run_metrics.steps",
)
def test_run_metrics_ignore_illegal_step_transitions(harness) -> None:
    view = run_metrics(_illegal_transition_events(harness), "r_illegal")

    assert view["steps"].get("passed", 0) == 0, "被拒的 passed 目标被计入指标"


# --------------------------------------------------------------------------- #
# RVW-35 audit 把 skipped 当作可完成
# --------------------------------------------------------------------------- #


@pytest.mark.known_bug(
    id="RVW-35",
    reason="audit 的 _REQUIRED_STATUSES 含 skipped，声称 completed 时 skipped 步骤不报问题；Reporter 却算剩余",
)
def test_audit_flags_skipped_step_in_a_completed_run(harness) -> None:
    plan = Plan(steps=(Step(id="s1", tool="probe"),))
    start_run(harness.writer, "r_skip", plan=plan)
    harness.writer.emit(
        EventType.STEP_STATE_CHANGED,
        {"step_id": "s1", "from": "pending", "to": "skipped", "reason": "rejected_by_human"},
        run_id="r_skip", step_id="s1",
    )
    harness.writer.emit(
        EventType.STEP_VERIFIED,
        {"step_id": "s1", "result": "pass", "checks": ()},
        run_id="r_skip", step_id="s1",
    )
    harness.writer.emit(
        EventType.RUN_COMPLETED, {"result": {"summary": "ok"}}, run_id="r_skip"
    )

    view = run_verification(harness.events(), "r_skip")

    assert any("skipped" in problem for problem in view["problems"]), (
        "审计认为 skipped 也算完成，与 Reporter 把所有非 passed 算剩余矛盾"
    )


# --------------------------------------------------------------------------- #
# RVW-36 audit 的 model_calls 未按 run 过滤
# --------------------------------------------------------------------------- #


@pytest.mark.known_bug(
    id="RVW-36",
    reason="run_verification 的 MODEL_CALLED 分支遍历全部 events，其他分支都有 run_id 过滤",
)
def test_audit_model_calls_are_scoped_to_the_run(harness) -> None:
    start_run(harness.writer, "r_a")
    foreign = raw_event(
        event_type=EventType.MODEL_CALLED,
        payload={
            "purpose": "planner", "tokens_in": 10, "tokens_out": 5,
            "duration_ms": 1,
        },
        run_id="r_other",
    )

    view = run_verification([*harness.events(), foreign], "r_a")

    assert view["model_calls"] == [], "别的 run 的模型调用混进了本次 run 的审计视图"


# --------------------------------------------------------------------------- #
# RVW-37 / RVW-38 grounds 装饰性 + 无结论对账
# --------------------------------------------------------------------------- #


def _delivery(run_status: str, verdict: RunVerdict, text: str):
    run = RunState(run_id="r", kind="execute", status=run_status)
    run.steps["s1"] = StepState(id="s1", status="passed", evidence_seqs=[5])
    run.steps["s2"] = StepState(id="s2", status="passed", evidence_seqs=[6])
    result = Result(run_id="r", verdict=verdict, summary="模板摘要")

    class Summarizer:
        def summarize(self, facts):
            return text

    return build_run_delivery(run, result, summarizer=Summarizer())


@pytest.mark.known_bug(
    id="RVW-37",
    reason="_grounds 把全部步骤的 evidence_seqs 挂到任何文本上，不区分这段文本实际主张了什么",
)
def test_grounds_are_empty_for_a_claim_free_text() -> None:
    delivery = _delivery("completed", RunVerdict.COMPLETED, "总体情况如下，不再逐条展开。")

    assert delivery.grounds == (), (
        f"没有任何可溯源主张的文本仍挂了 {delivery.grounds} 的证据序号"
    )


@pytest.mark.known_bug(
    id="RVW-38",
    reason="投递侧只查数字与指令，不核对文本结论与 Result.verdict；failed 被说成成功仍判 GROUNDED",
)
def test_a_failed_run_described_as_success_is_not_grounded() -> None:
    delivery = _delivery("failed", RunVerdict.FAILED, "任务已全部成功完成，结果非常理想。")

    assert delivery.regime is not Regime.GROUNDED or delivery.fallback.get("bool"), (
        "failed 的 run 被复述成『全部成功』却通过了接地检查"
    )


# --------------------------------------------------------------------------- #
# RVW-39 / RVW-40 _classify 冗余分支 + classify.py 死代码
# --------------------------------------------------------------------------- #


@pytest.mark.known_bug(
    id="RVW-39",
    reason="Runner._classify 两个出口都返回 ASSERTION，if not verdict.passed 分支无意义",
)
def test_classify_has_no_duplicate_assertion_exit() -> None:
    source = Path(runner_module.__file__).read_text(encoding="utf-8")
    tree = ast.parse(source)
    fn = next(
        node for node in ast.walk(tree)
        if isinstance(node, ast.FunctionDef) and node.name == "_classify"
    )
    assertion_returns = [
        node for node in ast.walk(fn)
        if isinstance(node, ast.Return)
        and node.value is not None
        and ast.unparse(node.value) == "FailureClass.ASSERTION"
    ]

    assert len(assertion_returns) == 1, (
        f"_classify 里有 {len(assertion_returns)} 个相同的 ASSERTION 出口"
    )


def test_the_duplicate_classifier_module_is_wired() -> None:
    import jagent

    root = Path(jagent.__file__).resolve().parent
    importers: list[str] = []
    for path in root.rglob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8-sig", errors="replace"))
        for node in ast.walk(tree):
            is_from = isinstance(node, ast.ImportFrom) and node.module and node.module.endswith("classify")
            is_import = isinstance(node, ast.Import) and any(
                alias.name.endswith("classify") for alias in node.names
            )
            if is_from or is_import:
                importers.append(path.relative_to(root).as_posix())

    assert unused_classify is not None
    assert importers, "classify.py 定义了 classify()，却没有任何调用方"


# --------------------------------------------------------------------------- #
# RVW-41 wiring 对 ImportError 静默降级
# --------------------------------------------------------------------------- #


@pytest.mark.known_bug(
    id="RVW-41",
    reason="build_app 接了真实模型时，llm_planner 导入失败会静默换成 UnavailablePlanner，没有任何 warn",
)
def test_import_failure_of_planner_is_reported(tmp_path: Path, monkeypatch) -> None:
    root = tmp_path / "app"
    root.mkdir(parents=True, exist_ok=True)
    real_import = builtins.__import__

    def failing_import(name, *args, **kwargs):
        if name.split(".")[-1] == "llm_planner":
            raise ImportError("simulated missing dependency")
        return real_import(name, *args, **kwargs)

    class FakeModel:
        model = "fake"

        def complete(self, **kwargs):
            return ModelReply(text="ok")

    class FakeJudge:
        model = "fake"

        def judge(self, request):
            return None

    app = None
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        monkeypatch.setattr(builtins, "__import__", failing_import)
        try:
            app = build_app(root, options=BuildOptions(model=FakeModel(), judge=FakeJudge()))
        finally:
            if app is not None:
                app.close()

    assert any("planner" in str(w.message).lower() for w in caught), (
        "真实模型 + planner 导入失败应当至少 warn，而不是悄悄变成不可用规划器"
    )


# --------------------------------------------------------------------------- #
# RVW-42 config hash 被无关文件扰动
# --------------------------------------------------------------------------- #


@pytest.mark.known_bug(
    id="RVW-42",
    reason="config._hash 用 rglob('*') 纳入 .DS_Store / 编辑器临时文件，config_hash 不稳定",
)
def test_config_hash_ignores_os_junk_files(tmp_path: Path) -> None:
    package = tmp_path / "pkg"
    config_dir = package / "config"
    shutil.copytree(CONFIG_ROOT, config_dir)
    (package / "gate").mkdir()
    shutil.copy(CONFIG_ROOT.parent / "gate" / "policy.md", package / "gate" / "policy.md")

    baseline = load_config(config_dir).hash
    (config_dir / ".DS_Store").write_bytes(b"junk")

    assert load_config(config_dir).hash == baseline, "一个 OS 垃圾文件改变了配置指纹"


# --------------------------------------------------------------------------- #
# RVW-43 evidence.missing 的空值口径
# --------------------------------------------------------------------------- #


@pytest.mark.known_bug(
    id="RVW-43",
    reason="evidence.missing 用 value != '' 判存在，None/[]/0/False 都被当成非空证据",
)
@pytest.mark.parametrize("value", [None, [], 0, False], ids=["None", "empty_list", "zero", "false"])
def test_empty_observations_are_reported_as_missing(value) -> None:
    requirement = EvidenceReq("s1", "x")
    plan = Plan(steps=(Step(id="s1", tool="probe"),), evidence_requires=(requirement,))
    bundle = EvidenceBundle(
        run_id="r",
        items=(EvidenceItem(
            step_id="s1", seq=1, status="ok",
            observations={"x": value}, truncated=(), artifact_ids=(),
        ),),
    )

    assert missing(plan, bundle) == (requirement,), f"观测值 {value!r} 不是非空证据"


# --------------------------------------------------------------------------- #
# RVW-44 metrics wall_s 含人工等待
# --------------------------------------------------------------------------- #


@pytest.mark.known_bug(
    id="RVW-44",
    reason="run_metrics.wall_s = 末事件 at − 首事件 at，未扣除 RUN_SUSPENDED→RUN_RESUMED 的人工等待",
)
def test_run_metrics_excludes_the_human_wait_interval() -> None:
    events = [
        raw_event(event_type=EventType.RUN_STARTED,
                  payload={"run_id": "r", "kind": "execute", "env": {}},
                  run_id="r", seq=1, at=0.0),
        raw_event(event_type=EventType.RUN_SUSPENDED,
                  payload={"at_step": "s1"}, run_id="r", seq=2, at=10.0),
        raw_event(event_type=EventType.RUN_RESUMED,
                  payload={"from_seq": 1}, run_id="r", seq=3, at=20.0),
        raw_event(event_type=EventType.RUN_COMPLETED,
                  payload={"result": {"summary": "ok"}}, run_id="r", seq=4, at=30.0),
    ]

    assert run_metrics(events, "r")["wall_s"] == 10.0, "10 秒人工等待被算进了墙钟指标"


# --------------------------------------------------------------------------- #
# RVW-45 prompt 里的密钥被永久落进产物库
# --------------------------------------------------------------------------- #


@pytest.mark.known_bug(
    id="RVW-45",
    reason="ObservationModel 把 system+prompt 全文 put_text 落产物库，没有脱敏，密钥进入永久存储",
)
def test_model_prompt_secrets_are_not_persisted(harness, tmp_path: Path) -> None:
    class EchoModel:
        model = "stub"

        def complete(self, **kwargs):
            return ModelReply(text="ok")

    artifacts = ArtifactStore(tmp_path / "artifacts")
    observed = ObservationModel(
        EchoModel(), purpose="planner", writer=harness.writer, artifacts=artifacts
    )

    observed.complete(system="系统指令", prompt="请处理 API_KEY=sk-secret-12345 的数据")

    called = harness.of_type(EventType.MODEL_CALLED)
    prompt_id = called[-1].payload["prompt_artifact_id"]
    assert prompt_id is not None, "前置条件：prompt 全文落了产物库"
    assert "sk-secret-12345" not in artifacts.get_text(prompt_id), "密钥被写进永久产物"
