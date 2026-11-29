"""M5 planner 注入沿用（W3）：active 标准起草前注入 prompt——命中场景沿用判定口径。

机制与 D-084 skills 注入同款：每次 plan() 现场扫描数据根，Budget 旋钮确定性裁剪，
装完下一轮生效无重启。信任层级（D-088 裁决）：标准是**用户确认过**的判定资产，
确认动作 = 语义归人（I10）；注入即告知 planner "命中场景沿用，未命中照常草拟"。
"""

from __future__ import annotations

from pathlib import Path

import json

from jagent.agent.llm_planner import LLMPlanner
from jagent.contracts import IntentDecision, IntentType
from jagent.harness.registry import build_default_registry
from jagent.standards import StandardAssertion, StandardRecord, save_standard


class FakeModel:
    """捕获 prompt 的假模型：规划应答一个最小合法计划（一步只读）。"""

    def __init__(self) -> None:
        self.prompts: list[str] = []

    def complete(self, *, system: str, prompt: str, temperature: float = 0.0):
        from jagent.ports import ModelReply

        self.prompts.append(prompt)
        plan = json.dumps(
            {
                "steps": [
                    {
                        "id": "read",
                        "tool": "fs.read",
                        "args": {"path": "a.md"},
                        "verify": {"postcondition": "observation_present", "params": {"name": "content"}},
                    }
                ]
            }
        )
        return ModelReply(text=plan)


def _decision() -> IntentDecision:
    return IntentDecision(type=IntentType.EXECUTE, confidence=0.9)


def _save_active(tmp_path: Path, standard_id: str = "order_paid") -> None:
    save_standard(
        tmp_path,
        StandardRecord(
            standard_id=standard_id,
            env_id="demo",
            scene="下单主链路",
            business="订单终态 = 已支付",
            assertion=StandardAssertion(
                predicate="field_eq", step_id="confirm", field="body_json.status", expected="PAID"
            ),
            source_run_id="run_src",
        ),
    )


def test_active_standards_are_injected_into_planner_prompt(tmp_path: Path) -> None:
    """Given 一条 active 标准，When planner 起草，Then prompt 注入场景与业务表达
    及"沿用/照常草拟"的口径说明。"""
    _save_active(tmp_path)
    model = FakeModel()
    registry = build_default_registry(tmp_path / "ws")
    planner = LLMPlanner(model, registry, standards_root=tmp_path)
    planner.plan(decision=_decision(), slots={}, tools=registry.descriptors(), text="再测一次下单")
    prompt = model.prompts[-1]
    assert "下单主链路" in prompt
    assert "订单终态 = 已支付" in prompt
    assert "沿用" in prompt


def test_disabled_standards_are_not_injected(tmp_path: Path) -> None:
    """Given 停用的标准，When 起草，Then 不注入（停用 = 退出评估与沿用）。"""
    _save_active(tmp_path, "order_paid")
    save_standard(
        tmp_path,
        StandardRecord(
            standard_id="retired",
            env_id="demo",
            scene="已停用场景",
            business="不应出现",
            assertion=StandardAssertion(predicate="status_eq", step_id="x", expected=200),
            source_run_id="run_src",
            status="disabled",
        ),
    )
    model = FakeModel()
    registry = build_default_registry(tmp_path / "ws")
    planner = LLMPlanner(model, registry, standards_root=tmp_path)
    planner.plan(decision=_decision(), slots={}, tools=registry.descriptors(), text="再测一次")
    assert "已停用场景" not in model.prompts[-1]
    assert "下单主链路" in model.prompts[-1]


def test_no_standards_root_or_empty_root_means_no_section(tmp_path: Path) -> None:
    """Given 没传 standards_root / 空目录，When 起草，Then 标准段不出现（诚实零态）。"""
    model = FakeModel()
    registry = build_default_registry(tmp_path / "ws")
    planner = LLMPlanner(model, registry)
    planner.plan(decision=_decision(), slots={}, tools=registry.descriptors(), text="测试")
    assert "用户确认的判定标准" not in model.prompts[-1]

    empty_model = FakeModel()
    (tmp_path / "standards").mkdir()
    empty_registry = build_default_registry(tmp_path / "ws")
    empty_planner = LLMPlanner(empty_model, empty_registry, standards_root=tmp_path)
    empty_planner.plan(decision=_decision(), slots={}, tools=empty_registry.descriptors(), text="测试")
    assert "用户确认的判定标准" not in empty_model.prompts[-1]
