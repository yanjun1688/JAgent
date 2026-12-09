"""交付里「事实块 / 解读」两个字段（thin-delivery wave S2）。

本片只做加法：`Delivery` 多两个字段，`build_run_delivery` 负责填，
`delivery_dict` 负责把它们送进事件与 API。旧字段（blocks/regime）本片不动，
下一片才切换语义、再下一片删除——保证每一片都全绿。

BDD：
1. 用户能看到的事实块，是代码从投影排出来的，不是模型写的；
2. 模型草稿只进 interpretation，一个字都不进 facts；
3. 模型挂了，事实块照常产出（事实不依赖模型）。
"""

from __future__ import annotations

from jagent.app.report_delivery import build_run_delivery, delivery_dict
from jagent.contracts import Result, RunStatus, RunVerdict, StepStatus
from jagent.harness.fold import RunState, StepState


def _run() -> RunState:
    run = RunState(run_id="run_1", kind="execute", status=RunStatus.COMPLETED)
    run.steps["s1"] = StepState(
        id="s1",
        status=StepStatus.PASSED,
        attempts=1,
        observations={"ok": True, "exit_code": 0, "stdout": "hello"},
    )
    return run


def _result() -> Result:
    return Result(run_id="run_1", verdict=RunVerdict.COMPLETED, summary="1/1 步通过")


class Summarizer:
    def __init__(self, text: str) -> None:
        self.text = text

    def summarize(self, facts: dict) -> str:
        return self.text


class BrokenSummarizer:
    def summarize(self, facts: dict) -> str:
        raise RuntimeError("model down")


def test_facts_are_code_written_and_separate_from_the_draft() -> None:
    delivery = build_run_delivery(_run(), _result(), summarizer=Summarizer("这是一段解读。"))

    assert delivery.facts.startswith("【事实】")
    assert "hello" in delivery.facts, "事实块要能看到工具输出"
    assert "这是一段解读。" in delivery.interpretation
    assert "这是一段解读。" not in delivery.facts, "模型措辞不得混进事实块"


def test_model_failure_keeps_the_facts() -> None:
    delivery = build_run_delivery(_run(), _result(), summarizer=BrokenSummarizer())

    assert delivery.facts.startswith("【事实】"), "模型挂了，事实照常给"
    assert delivery.interpretation == ""
    assert delivery.fallback.get("bool") is True


def test_payload_carries_both_halves() -> None:
    delivery = build_run_delivery(_run(), _result(), summarizer=Summarizer("解读"))
    payload = delivery_dict(delivery)

    assert payload is not None
    assert payload["facts"].startswith("【事实】")
    assert payload["interpretation"] == "解读"
