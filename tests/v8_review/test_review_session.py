r"""评审发现 · 会话 / API 层缺陷复现。

对应审查报告的 Major：跨会话事件错配、恢复上下文丢失、跳过的非必需步骤
导致整轮失败。用例直接走公开 API（Session / Runner），不经过 HTTP，
以便把"谁写了事件、谁丢了上下文"定位到具体组件。
"""

from __future__ import annotations

from jagent.app.runner import RunnerDeps
from pathlib import Path

import pytest

from jagent.app.runner import Runner
from jagent.contracts import Budget, EventType, Plan, Step
from jagent.harness.artifacts import ArtifactStore
from jagent.harness.executor import Executor
from jagent.harness.fold import StepState
from jagent.harness.human import HumanCenter
from jagent.harness.registry import ToolRegistry
from jagent.harness.repair import HeuristicRepairer
from jagent.harness.report import Reporter
from jagent.harness.verify import Verifier
from jagent.wiring import Writer, build_app

from .conftest import start_run


def _runner(harness) -> Runner:
    return Runner(
        deps=RunnerDeps(writer=harness.writer,
        executor=Executor(
            ToolRegistry(),
            ArtifactStore(harness.root / "artifacts"),
            harness.writer,
            workspace=harness.ws,
        ),
        verifier=Verifier(),
        repairer=HeuristicRepairer(),
        reporter=Reporter(),
        human=HumanCenter(harness.writer),
        budget=Budget()),
    )


# --------------------------------------------------------------------------- #
# RVW-15 decision / cancel 用默认 session 的 Writer，事件 session_id 错配
# --------------------------------------------------------------------------- #


@pytest.mark.known_bug(
    id="RVW-15",
    reason="API 的 decision/cancel 调 app_obj.session（默认 s_main），不是 run 所属会话，事件被打上错误的 session_id",
)
def test_cancel_of_another_sessions_run_keeps_the_owner_session_id(tmp_path: Path) -> None:
    root = tmp_path / "app"
    root.mkdir(parents=True, exist_ok=True)
    app = build_app(root)
    try:
        owner = app.create_session()
        owner_writer = Writer(app.store, app.world, owner)
        start_run(owner_writer, "r_foreign")
        app.writer.emit(
            EventType.RUN_SUSPENDED, {"at_step": "s1"}, run_id="r_foreign"
        )
        assert app.world.runs["r_foreign"].status == "waiting_human"

        app.session.cancel_run("r_foreign", reason="test")

        cancelled = [
            event
            for event in app.store.read()
            if event.type is EventType.RUN_CANCELLED and event.run_id == "r_foreign"
        ]
        assert cancelled and cancelled[-1].session_id == owner, (
            "取消别人的 run，取消事件却盖上了默认会话的 session_id"
        )
    finally:
        app.close()


# --------------------------------------------------------------------------- #
# RVW-16 resolve 失败时 _pending_turns 上下文被丢弃
# --------------------------------------------------------------------------- #


@pytest.mark.known_bug(
    id="RVW-16",
    reason="Session.resume_run 先 pop _pending_turns 再 resolve；resolve=False（过期/重复 token）时不回滚，上下文永久丢失",
)
def test_failed_resolution_preserves_resume_context(tmp_path: Path, monkeypatch) -> None:
    root = tmp_path / "app"
    root.mkdir(parents=True, exist_ok=True)
    app = build_app(root)
    try:
        start_run(app.writer, "r_ctx")
        HumanCenter(app.writer).request("r_ctx", "s1", "payload-hash")
        context = ("SENTINEL_DECISION", "原始用户问题")
        app.session._pending_turns["r_ctx"] = context

        monkeypatch.setattr(app.session.human, "resolve", lambda *a, **k: False)

        outcome = app.session.resume_run("r_ctx", "approve")

        assert outcome.status == "waiting_human"
        assert app.session._pending_turns.get("r_ctx") == context, (
            "一次失败的解析把恢复上下文吃掉了，后续成功恢复只能降级到空决策"
        )
    finally:
        app.close()


# --------------------------------------------------------------------------- #
# RVW-17 跳过的非必需步骤让整轮失败
# --------------------------------------------------------------------------- #


@pytest.mark.known_bug(
    id="RVW-17",
    reason="Runner 把被人工拒绝的非必需步骤剪枝为 skipped，但 _finish/_next_step 只认 passed，run 反而 failed",
)
def test_run_completes_when_only_a_non_required_step_was_skipped(harness) -> None:
    start_run(harness.writer, "r_skip")
    plan = Plan(
        steps=(
            Step(id="s_optional", tool="probe", required=False),
            Step(id="s_required", tool="probe"),
        )
    )
    run = harness.world.runs["r_skip"]
    run.plan = plan
    run.steps["s_optional"] = StepState(id="s_optional", status="skipped")
    run.steps["s_required"] = StepState(id="s_required", status="passed")

    outcome = _runner(harness)._finish("r_skip")

    assert outcome.status == "completed", (
        "非必需步骤已被合法跳过，run 却因 'unfinished:s_optional' 被判失败"
    )
