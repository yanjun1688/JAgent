"""事实块（facts block）：代码写给用户看的执行事实，不含任何模型文本。

这个 wave 的形状：一次回答 = **事实块**（代码写，固定格式）+ **模型解读**（模型写）。
本文件只测事实块这一半——它是纯函数，输入是 fold 投影（RunState）与终态 Result。

BDD 场景（谁是用户、看到什么）：
1. 成功的 run：用户能看到每一步「做了什么、结果是什么」，以及「几步通过」的结论；
2. 失败的 run：用户能看到失败原因，而不是只看到"失败"两个字；
3. 输出很长：用户看到摘要，不看到几千行把气泡撑爆；
4. 事实块里不出现模型的话——模型说错了，也只错在解读那一半。
"""

from __future__ import annotations

from jagent.app.facts_block import render_facts
from jagent.contracts import Result, RunStatus, RunVerdict, StepStatus
from jagent.harness.fold import RunState, StepState


def _run(*, status: str = RunStatus.COMPLETED, fail_reason: str = "") -> RunState:
    run = RunState(run_id="run_1", kind="execute", status=status)
    run.fail_reason = fail_reason
    run.steps["s1"] = StepState(
        id="s1",
        status=StepStatus.PASSED,
        attempts=1,
        observations={"ok": True, "exit_code": 0, "stdout": "hello\n", "content": "hello"},
        artifact_refs=("art_1",),
    )
    run.steps["s2"] = StepState(
        id="s2",
        status=StepStatus.FAILED,
        attempts=2,
        observations={"ok": False, "exit_code": 2, "stderr": "no such file"},
        error_code="command_failed",
        verified_reason="assertion_failed: ok == true -> False",
    )
    return run


def _result(verdict: RunVerdict = RunVerdict.COMPLETED) -> Result:
    return Result(run_id="run_1", verdict=verdict, summary="1/2 步通过")


def test_each_step_shows_what_it_did_and_how_it_ended() -> None:
    """场景 1：每一步都有 id、工具、状态、输出——用户不用翻日志。"""

    text = render_facts(_run(), _result())

    assert "s1" in text and "s2" in text
    assert "通过" in text and "失败" in text
    assert "hello" in text, "工具输出必须露出来，否则事实块没有信息量"
    assert "no such file" in text


def test_block_ends_with_verdict_and_counts() -> None:
    """场景 1：结论由代码写（步数与判定），不是模型复述。"""

    text = render_facts(_run(), _result())

    assert "completed" in text or "已完成" in text
    assert "1/2" in text, "通过步数 / 总步数必须由投影算出来"


def test_failed_run_shows_the_reason() -> None:
    """场景 2：失败要给人话，不能只写「失败」。"""

    text = render_facts(_run(status=RunStatus.FAILED, fail_reason="unfinished:s2"), _result(RunVerdict.FAILED))

    assert "unfinished:s2" in text


def test_long_observation_is_truncated() -> None:
    """场景 3：长输出截断并注明，事实块不能撑爆气泡。"""

    run = _run()
    run.steps["s1"].observations = {"ok": True, "stdout": "x" * 5000}

    text = render_facts(run, _result(), value_chars=200)

    assert len(text) < 1500, "事实块必须有硬上限"
    assert "截断" in text or "…" in text


def test_model_text_never_leaks_into_facts() -> None:
    """场景 4：事实块只由代码写——Result.summary 里的模型措辞不得混进来。"""

    result = Result(run_id="run_1", verdict=RunVerdict.COMPLETED, summary="模型写的花言巧语")
    text = render_facts(_run(), result)

    assert "花言巧语" not in text


def test_test_verdict_is_written_by_code_not_by_the_model() -> None:
    """场景 5：测试结论必须由代码从观测写出来（I3）。

    执行完成不等于通过；工具报告里的 status_verdict 要进事实块。
    """

    run = RunState(run_id="run_1", kind="execute", status=RunStatus.COMPLETED)
    run.steps["s1"] = StepState(
        id="s1",
        status=StepStatus.PASSED,
        attempts=1,
        observations={
            "ok": True,
            "plan_id": "plan_x",
            "status_verdict": "failed",
            "summary": "0/1 条断言通过",
        },
    )

    text = render_facts(run, _result())

    assert "测试结论" in text
    assert "未通过" in text
    assert "0/1" in text
    # 执行终态仍然如实写"执行完成"，两者不混。
    assert "执行完成" in text
