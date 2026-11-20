r"""第二轮评审 · 主结论缺陷复现（A 组）。

对应 RVW-23…RVW-29：amend 当 approve、大整数摘要碰撞、数字接地过松、
墙钟预算不累计、approved 集合无对账。全部走公开契约，生产代码不改。
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from jagent.app.runner import RunOutcome
from jagent.contracts import Step, digest_of
from jagent.grounding import check_numbers
from jagent.harness.human import HumanCenter
from jagent.harness.reconcile import reconcile_in_doubt
from jagent.wiring import build_app

from .conftest import start_run


# --------------------------------------------------------------------------- #
# RVW-23 amend 决策被折叠成 approve
# --------------------------------------------------------------------------- #


@pytest.mark.known_bug(
    id="RVW-23",
    reason="Session.resume_run 只特判 reject；amend 与 approve 同走 approved={step_id}，没有改参数/重新审批路径",
)
def test_amend_decision_is_not_executed_as_approve(tmp_path: Path, monkeypatch) -> None:
    root = tmp_path / "app"
    root.mkdir(parents=True, exist_ok=True)
    app = build_app(root)
    try:
        start_run(app.writer, "r_amend")
        HumanCenter(app.writer).request("r_amend", "s1", "payload-hash")

        resumed: list[object] = []

        def fake_resume(*args, **kwargs):
            resumed.append((args, kwargs))
            return RunOutcome(run_id="r_amend", status="waiting_human")

        monkeypatch.setattr(app.session.runner, "resume", fake_resume)

        app.session.resume_run("r_amend", "amend")

        assert resumed == [], (
            "人选了「修改」，Session 却像「同意」一样直接恢复执行（用原参数）"
        )
    finally:
        app.close()


# --------------------------------------------------------------------------- #
# RVW-24 / RVW-25 大整数在规范化里折成浮点
# --------------------------------------------------------------------------- #


@pytest.mark.known_bug(
    id="RVW-24",
    reason="contracts._normalize 把所有 int 变 float，超过 2^53 的整数碰撞，digest_of 无法区分",
)
def test_digests_of_large_distinct_integers_differ() -> None:
    first = digest_of({"amount": 9007199254740992})
    second = digest_of({"amount": 9007199254740993})

    assert first != second, "两个不同的大整数金额得到了同一个摘要"


@pytest.mark.known_bug(
    id="RVW-25",
    reason="_payload_hash 依赖 digest_of；不同大整数参数得到同一 approved_hash，审批『批准 A 执行 B』防线失效",
)
def test_approval_payload_binding_distinguishes_large_integers() -> None:
    from jagent.app.runner import _payload_hash

    approved = Step(
        id="s1", tool="transfer",
        args={"to_id": 9223372036854775807, "amount": 9007199254740993},
    )
    executed = Step(
        id="s1", tool="transfer",
        args={"to_id": 9223372036854775806, "amount": 9007199254740992},
    )

    assert _payload_hash(approved) != _payload_hash(executed), (
        "两个不同的收款人/金额共享同一 payload_hash，stale-approval 守卫会放行未批准的参数"
    )


# --------------------------------------------------------------------------- #
# RVW-26 / RVW-27 数字接地把事实包里的杂项数字当作事实
# --------------------------------------------------------------------------- #


@pytest.mark.known_bug(
    id="RVW-26",
    reason="check_numbers 的 _haystack 把 run_id 等事实一起搜索，编造的短数字因 hex run_id 里的数字而过检",
)
def test_fabricated_short_number_is_not_grounded_by_run_id() -> None:
    facts = {"run_id": "abc7def", "verdict": "failed", "steps": []}

    grounded, missing = check_numbers("PE 为 7。", facts)

    assert not grounded, f"编造的 7 被 run_id 里的数字接地了: missing={missing}"


@pytest.mark.known_bug(
    id="RVW-27",
    reason="_haystack 去掉所有逗号，观测里的列表 '1,2' 变成 '12'，让编造的 12 过检",
)
def test_comma_stripping_does_not_merge_separate_numbers() -> None:
    facts = {"observations": {"data": "1,2"}}

    grounded, missing = check_numbers("数值为 12。", facts)

    assert not grounded, f"1,2 被拼接成 12 后把编造的 12 接地了: missing={missing}"


# --------------------------------------------------------------------------- #
# RVW-28 墙钟预算不跨 drive 累计
# --------------------------------------------------------------------------- #


@pytest.mark.known_bug(
    id="RVW-28",
    reason="drive 的 wall 检查只看本次 started，从不读 run.budget['wall_s']；resume 可无限延长总时长",
)
def test_wall_clock_budget_accumulates_across_drives(harness, monkeypatch) -> None:
    import jagent.app.runner as runner_module

    from .test_review_session import _runner

    start_run(harness.writer, "r_wall")
    harness.writer.budget("r_wall", "wall_s", delta=1000.0)
    assert harness.world.runs["r_wall"].budget["wall_s"] >= 1000.0

    monkeypatch.setattr(runner_module, "time", SimpleNamespace(time=lambda: 0.0))

    outcome = _runner(harness).drive("r_wall")

    assert outcome.reason == "wall_clock_exceeded", (
        "已累计 1000s 墙钟预算，新一次 drive 却当作 0，没有按 run 总时长拦截"
    )


# --------------------------------------------------------------------------- #
# RVW-29 approved 集合没有对账日志
# --------------------------------------------------------------------------- #


@pytest.mark.known_bug(
    id="RVW-29",
    reason="reconcile_in_doubt 看到 approved 里的 step_id 就重排队，不核对日志里是否真有 approval.received",
)
def test_approved_alone_cannot_clear_an_in_doubt_step() -> None:
    from jagent.contracts import Plan, Step
    from jagent.harness.fold import RunState, StepState

    run = RunState(run_id="r_doubt", kind="execute")
    run.plan = Plan(steps=(Step(id="s1", tool="shell.exec"),))
    run.steps["s1"] = StepState(
        id="s1", status="running", started_seq=5, finished_seq=0
    )

    asked = reconcile_in_doubt(run, approved=frozenset({"s1"}))

    assert "s1" in asked, (
        "日志里没有任何 approval.received，仅凭调用方传的 approved 就把悬案当已批准重跑"
    )
