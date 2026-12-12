"""W2 计划期引用校验：上游结构 → 下游入参，冻结前对账。

设计边界：只读**结构**，不读数据；拿不到上游结构时放行（校验是加速器，
不是新的事实源）。
"""

from __future__ import annotations

import json

from pathlib import Path

from fastapi.testclient import TestClient

from jagent.pes.contracts import Step, ToolSpec
from jagent.pes.model import ScriptedModel
from jagent.pes.reference_check import check_references
from jagent.pes.types import FrozenPlan
from jagent.pes.wiring import build_pes, create_app

SEARCH_TOOL = "meta.search"
PRICES_TOOL = "a.prices"

SEARCH_SCHEMA = {
    "type": "object",
    "properties": {
        "data": {
            "type": "object",
            "properties": {
                "item": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {"thscode": {"type": "string"}},
                        "required": ["thscode"],
                    },
                }
            },
        }
    },
}

PRICES_SPEC = ToolSpec(
    name=PRICES_TOOL,
    version="1",
    args_schema={
        "type": "object",
        "properties": {
            "thscode": {"type": "string"},
            "start": {"type": "integer", "description": "必填，起始时间，毫秒 Unix 时间戳"},
            "limit": {"type": "integer"},
        },
    },
)


def _frozen(*steps: Step) -> FrozenPlan:
    return FrozenPlan(
        draft=None,  # type: ignore[arg-type] - 校验只读 steps/tool
        steps=steps,
        capability_snapshot={},
        tool_snapshot=(),
        tool_snapshot_hash="",
        version=1,
        digest="",
        frozen_at=0.0,
    )


def _check(steps: list[Step], schemas: dict | None = None) -> list[str]:
    plan = _frozen(*steps)
    return check_references(
        plan,
        schemas if schemas is not None else {SEARCH_TOOL: SEARCH_SCHEMA},
        {PRICES_TOOL: PRICES_SPEC},
    )


def test_good_reference_passes() -> None:
    issues = _check(
        [
            Step(id="t1", tool=SEARCH_TOOL),
            Step(
                id="t2",
                tool=PRICES_TOOL,
                args={"thscode": "{{t1.data.item[0].thscode}}"},
                depends_on=("t1",),
            ),
        ]
    )
    assert issues == []


def test_single_array_container_drill_is_accepted() -> None:
    """模型写 `data.0.thscode`（唯一数组容器下钻）不能误判成错。"""
    issues = _check(
        [
            Step(id="t1", tool=SEARCH_TOOL),
            Step(id="t2", tool=PRICES_TOOL, args={"thscode": "{{t1.data.0.thscode}}"}, depends_on=("t1",)),
        ]
    )
    assert issues == []


def test_missing_field_lists_available() -> None:
    issues = _check(
        [
            Step(id="t1", tool=SEARCH_TOOL),
            Step(id="t2", tool=PRICES_TOOL, args={"thscode": "{{t1.data.trading_days.0.thscode}}"}, depends_on=("t1",)),
        ]
    )
    assert issues and "可用字段" in issues[0], issues


def test_reference_without_declared_dependency_is_accepted() -> None:
    """P0 回归：模型忘了写 depends_on 也不能误拒——freeze 会把被引用步补进依赖。"""
    issues = _check(
        [
            Step(id="t1", tool=SEARCH_TOOL),
            Step(id="t2", tool=PRICES_TOOL, args={"thscode": "{{t1.data.item[0].thscode}}"}),
        ]
    )
    assert issues == [], issues


def test_type_mismatch_is_rejected() -> None:
    issues = _check(
        [
            Step(id="t1", tool=SEARCH_TOOL),
            Step(
                id="t2",
                tool=PRICES_TOOL,
                args={"limit": "{{t1.data.item[0].thscode}}"},
                depends_on=("t1",),
            ),
        ]
    )
    assert issues and "需要 integer" in issues[0], issues


def test_millisecond_hint_is_named() -> None:
    issues = _check(
        [
            Step(id="t1", tool=SEARCH_TOOL),
            Step(
                id="t2",
                tool=PRICES_TOOL,
                args={"start": "{{t1.data.item[0].thscode}}"},
                depends_on=("t1",),
            ),
        ]
    )
    assert issues and "毫秒" in issues[0], issues


def test_unknown_schema_passes() -> None:
    """没学到结构 → 放行，不能把合法计划拒掉。"""
    issues = _check(
        [
            Step(id="t1", tool=SEARCH_TOOL),
            Step(id="t2", tool=PRICES_TOOL, args={"thscode": "{{t1.whatever}}"}, depends_on=("t1",)),
        ],
        schemas={},
    )
    assert issues == []


BAD_PLAN = {
    "kind": "plan",
    "rationale": "引用一个不存在的字段",
    "tasks": [
        {"key": "t1", "capability": "fs_write", "args": {"path": "a.txt", "content": "x"}, "depends_on": []},
        {
            "key": "t2",
            "capability": "fs_read",
            "args": {"path": "{{t1.data.nope}}"},
            "depends_on": ["t1"],
        },
    ],
}


def test_bad_reference_is_rejected_before_execution(tmp_path: Path) -> None:
    """W2：坏引用在计划期就被拒，不会执行任何一步。"""
    # 先有"学到的结构"，计划期校验才有据可依（W1 的产物）
    (tmp_path / "observed_schemas.json").write_text(
        json.dumps(
            {
                "tools": {
                    "fs.write": {
                        "schema": {
                            "type": "object",
                            "properties": {
                                "ok": {"type": "boolean"},
                                "data": {"type": "object", "properties": {"path": {"type": "string"}}},
                            },
                            "required": ["ok"],
                        }
                    }
                }
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    app = build_pes(
        tmp_path,
        model=ScriptedModel([BAD_PLAN, BAD_PLAN, BAD_PLAN]),
        with_mcp=False,
    )
    try:
        client = TestClient(create_app(app))
        reply = client.post("/chat", json={"text": "写再读", "session_id": "w2"}).json()
        assert reply["status"] != "answered" or reply["result"]["steps"] == [], reply["status"]
        events = app.store.read(run_id=reply["run_id"])
        rejected = [event for event in events if event.type.value == "plan.rejected"]
        assert rejected, [event.type.value for event in events]
        details = [
            issue.get("detail") or issue.get("kind")
            for event in rejected
            for issue in (event.payload.get("issues") or [])
        ]
        assert any("nope" in str(item) or "可用字段" in str(item) for item in details), details
        assert not [event for event in events if event.type.value == "step.finished"]
    finally:
        app.close()


def test_string_arg_accepts_integer_reference() -> None:
    """类型矩阵与运行时对齐：整数能进字符串参数，计划期不该拒。"""
    from jagent.pes.contracts import ToolSpec as Spec

    counter = Spec(
        name="b.counter",
        version="1",
        args_schema={"type": "object", "properties": {"label": {"type": "string"}}},
    )
    plan = _frozen(
        Step(id="t1", tool="a.stats"),
        Step(id="t2", tool="b.counter", args={"label": "{{t1.n}}"}, depends_on=("t1",)),
    )
    issues = check_references(
        plan,
        {"a.stats": {"type": "object", "properties": {"n": {"type": "integer"}}}},
        {"b.counter": counter},
    )
    assert issues == [], issues
