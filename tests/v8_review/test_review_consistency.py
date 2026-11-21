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


def test_audit_ignores_illegal_step_transitions(harness) -> None:
    view = run_verification(_illegal_transition_events(harness), "r_illegal")

    assert view["steps"][0]["status"] != "passed", (
        "一条 illegal=True 的 pending→passed 被审计当成真实终态"
    )


def test_run_metrics_ignore_illegal_step_transitions(harness) -> None:
    view = run_metrics(_illegal_transition_events(harness), "r_illegal")

    assert view["steps"].get("passed", 0) == 0, "被拒的 passed 目标被计入指标"


# --------------------------------------------------------------------------- #
# RVW-35 audit 把 skipped 当作可完成
# --------------------------------------------------------------------------- #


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


def test_grounds_are_empty_for_a_claim_free_text() -> None:
    delivery = _delivery("completed", RunVerdict.COMPLETED, "总体情况如下，不再逐条展开。")

    assert delivery.grounds == (), (
        f"没有任何可溯源主张的文本仍挂了 {delivery.grounds} 的证据序号"
    )


def test_a_failed_run_described_as_success_is_delivered_with_the_system_verdict_adjacent() -> None:
    """D-058：判定槽位化后成败词表退役——模型复述错判定不再有词表拦截。

    替代保证：系统判定块（verified，claims 记账本判定）与解读块（unverified）
    并排呈现——错误复述不可能冒充系统判定。残余风险：普通用户忽视分块标签
    （有意识接受；判定词是开放集，无边界可知的 Sensor，Guide 成对退役）。
    """
    delivery = _delivery("failed", RunVerdict.FAILED, "任务已全部成功完成，结果非常理想。")

    assert delivery.regime is Regime.GROUNDED, "手写判定词无 Sensor（开放集），regime 只随数字走"
    assert any(
        claim.kind == "verdict" and claim.ref == "run.verdict" and claim.value == "模板摘要"
        for claim in delivery.claims
    ), "系统判定块必须在场（verified）——错误复述不可能冒充它"
    assert any(
        block.kind == "verdict" and block.regime is Regime.VERIFIED for block in delivery.blocks
    )


def test_slot_rendered_number_is_cited_to_its_own_step() -> None:
    """D-048 的溯源诉求由槽位结构性达成：数字只指回它所在的那步，全量兜底不复存在。"""
    run = RunState(run_id="r", kind="execute", status="completed")
    run.steps["s1"] = StepState(
        id="s1", status="passed", evidence_seqs=[5], observations={"data": "0.032"}
    )
    run.steps["s2"] = StepState(
        id="s2", status="passed", evidence_seqs=[6], observations={"data": "无相关数据"}
    )
    result = Result(run_id="r", verdict=RunVerdict.COMPLETED, summary="模板摘要")

    class Summarizer:
        def summarize(self, facts):
            return "关键数据 [[s1.data]]。"

    delivery = build_run_delivery(run, result, summarizer=Summarizer())
    assert delivery.regime is Regime.GROUNDED
    assert "0.032" in delivery.text
    assert delivery.grounds == (5,), "槽位溯源只指向该步，不再有全量证据兜底"


def test_prose_percent_number_is_delivered_unverified() -> None:
    """事实 0.032 / 正文手写 3.2%：数字对账已退役（D-057），整段降档 unverified 照投。"""
    run = RunState(run_id="r", kind="execute", status="completed")
    run.steps["s1"] = StepState(
        id="s1", status="passed", evidence_seqs=[5], observations={"data": "0.032"}
    )
    run.steps["s2"] = StepState(
        id="s2", status="passed", evidence_seqs=[6], observations={"data": "无相关数据"}
    )
    result = Result(run_id="r", verdict=RunVerdict.COMPLETED, summary="模板摘要")

    class Summarizer:
        def summarize(self, facts):
            return "关键数据 3.2%。"

    delivery = build_run_delivery(run, result, summarizer=Summarizer())
    assert delivery.regime is Regime.UNVERIFIED, "手写数字不许 grounded（只认槽位构造）"
    assert delivery.grounds == ()
    assert "3.2%" in delivery.text, "手写数字照投不没收（诚实软失败）"


# --------------------------------------------------------------------------- #
# RVW-40 classify.py 死代码（已转正，见下方）
# --------------------------------------------------------------------------- #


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

    app = None
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        monkeypatch.setattr(builtins, "__import__", failing_import)
        try:
            app = build_app(root, options=BuildOptions(model=FakeModel()))
        finally:
            if app is not None:
                app.close()

    assert any("planner" in str(w.message).lower() for w in caught), (
        "真实模型 + planner 导入失败应当至少 warn，而不是悄悄变成不可用规划器"
    )


# --------------------------------------------------------------------------- #
# RVW-42 config hash 被无关文件扰动
# --------------------------------------------------------------------------- #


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
