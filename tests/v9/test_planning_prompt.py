"""Planner 系统提示词（单轮/多轮 Job 模式）契约与接线测试。"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from jagent.pes.capability import CapabilityCatalog
from jagent.pes.pipeline import RequestSpec
from jagent.pes.planning import llm_plan
from jagent.pes.ports import ModelReply
from jagent.pes.types import Capability
from jagent.pes.wiring import build_pes


class _RecordingModel:
    """记录每次 model.complete() 收到的 system prompt，并返回预设文本序列。"""

    def __init__(self, replies: list[dict[str, Any]]) -> None:
        self._replies = [json.dumps(r, ensure_ascii=False) for r in replies]
        self.systems: list[str] = []

    def complete(
        self,
        *,
        system: str,
        prompt: str,
        temperature: float = 0.0,
        thinking: str = "inherit",
    ) -> ModelReply:
        self.systems.append(system)
        text = self._replies.pop(0) if self._replies else "{}"
        return ModelReply(text=text, tokens_in=10, tokens_out=10)


def _sample_catalog() -> CapabilityCatalog:
    cap = Capability(
        name="fs_list",
        provider="fs",
        description="列出目录内容",
        when_to_use="列出目录内容",
        tools=("fs.list",),
        input_schema={"type": "object", "properties": {"path": {"type": "string"}}, "required": ["path"]},
        paradigm="flow",
    )
    return CapabilityCatalog((cap,))


def test_llm_plan_system_prompt_handles_single_and_multi_epoch() -> None:
    plan_reply = {
        "kind": "plan",
        "rationale": "列目录",
        "tasks": [{"key": "t1", "capability": "fs_list", "args": {"path": "."}, "depends_on": []}],
    }
    single_model = _RecordingModel([plan_reply])
    res_single = llm_plan(single_model, _sample_catalog(), "列出当前目录", max_steps=4, multi_epoch=False)
    assert res_single is not None and res_single.kind == "plan"
    sys_single = single_model.systems[0]
    assert "{{t1.字段路径}}" in sys_single
    assert "depends_on" in sys_single
    assert "纯注释占位符" in sys_single
    assert "多轮 Job 模式" not in sys_single

    multi_model = _RecordingModel([plan_reply])
    res_multi = llm_plan(multi_model, _sample_catalog(), "列出当前目录", max_steps=4, multi_epoch=True)
    assert res_multi is not None and res_multi.kind == "plan"
    sys_multi = multi_model.systems[0]
    assert "多轮 Job 模式" in sys_multi
    assert "不要重复执行已完成的查询" in sys_multi


def test_pipeline_passes_multi_epoch_based_on_summary_scope(tmp_path: Path) -> None:
    plan_reply = {
        "kind": "plan",
        "rationale": "列目录",
        "tasks": [{"key": "t1", "capability": "fs_list", "args": {"path": "."}, "depends_on": []}],
    }
    sum_reply = {
        "conclusion": "完成。",
        "reasons": [{"text": "已列目录", "kind": "sourced", "ref": "step:t1"}],
    }
    model = _RecordingModel([plan_reply, sum_reply, plan_reply, sum_reply])
    app = build_pes(tmp_path, model=model, with_mcp=False)
    try:
        app.pipeline.handle(RequestSpec(text="列出目录", session_id="s1", request_id="r1", summary_scope="request"))
        app.pipeline.handle(
            RequestSpec(text="列出目录", session_id="job:j1", request_id="r2", summary_scope="epoch_delta")
        )
    finally:
        app.close()

    # 第 0 次为 request planning，第 2 次为 epoch_delta planning
    assert "多轮 Job 模式" not in model.systems[0]
    assert "多轮 Job 模式" in model.systems[2]
