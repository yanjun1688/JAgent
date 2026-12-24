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
from jagent.pes.reference_check import check_references, reference_issues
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


def test_self_reference_is_rejected() -> None:
    """R3：引用自己永远拿不到值（执行期才会暴露），计划期直接拒。"""
    issues = _check([Step(id="t1", tool=SEARCH_TOOL, args={"q": "{{t1.data.item[0].thscode}}"})])
    assert issues and "自身" in issues[0], issues


def test_downstream_reference_is_rejected() -> None:
    """R3：引用一个（间接）依赖当前步的步骤，补依赖就会成环。"""
    issues = _check(
        [
            Step(id="t1", tool=PRICES_TOOL, args={"thscode": "{{t2.data.item[0].thscode}}"}),
            Step(id="t2", tool=SEARCH_TOOL, depends_on=("t1",)),
        ]
    )
    assert issues and "下游" in issues[0], issues


def test_reference_to_later_step_is_allowed_when_acyclic() -> None:
    """R3：后定义的步只要不依赖当前步，就由 freeze 补依赖重排，不该误拒。"""
    issues = _check(
        [
            Step(id="t1", tool=PRICES_TOOL, args={"thscode": "{{t2.data.item[0].thscode}}"}),
            Step(id="t2", tool=SEARCH_TOOL),
        ]
    )
    assert issues == [], issues


def test_pipeline_rejects_self_and_downstream_references(tmp_path: Path) -> None:
    """R3 端到端：自引用 / 下游引用都在计划期被拒，并在重试后继续。"""
    plans = {
        "self": {
            "kind": "plan",
            "rationale": "引用自己",
            "tasks": [
                {
                    "key": "t1",
                    "capability": "fs_write",
                    "args": {"path": "{{t1.data.path}}", "content": "x"},
                    "depends_on": [],
                }
            ],
        },
        "downstream": {
            "kind": "plan",
            "rationale": "引用下游",
            "tasks": [
                {
                    "key": "t1",
                    "capability": "fs_write",
                    "args": {"path": "{{t2.data}}", "content": "x"},
                    "depends_on": [],
                },
                {"key": "t2", "capability": "fs_read", "args": {"path": "a.txt"}, "depends_on": ["t1"]},
            ],
        },
    }
    good_plan = {
        "kind": "plan",
        "rationale": "写一个文件",
        "tasks": [{"key": "t1", "capability": "fs_write", "args": {"path": "b.txt", "content": "x"}, "depends_on": []}],
    }
    summary = {
        "conclusion": "已写入 b.txt。",
        "reasons": [{"text": "写入通过读回校验", "kind": "sourced", "ref": "step:t1"}],
    }

    for name, bad in plans.items():
        app = build_pes(tmp_path / name, model=ScriptedModel([bad, good_plan, summary]), with_mcp=False)
        try:
            client = TestClient(create_app(app))
            run_id = client.post("/chat", json={"text": "写文件", "session_id": f"r3_{name}"}).json()["run_id"]
            events = app.store.read(run_id=run_id)
            rejected = [event for event in events if event.type.value == "plan.rejected"]
            assert rejected, f"{name}: 坏引用必须落 plan.rejected"
            issue = rejected[0].payload["issues"][0]
            assert issue["code"] == "reference", issue
            expected = "自身" if name == "self" else "下游"
            assert expected in issue["detail"], issue
            assert app.store.read(run_id=run_id)[-1].type.value == "run.completed", name
        finally:
            app.close()


def test_case_variant_reference_names_the_real_step() -> None:
    """R3：大小写写错时，报错要指出真正的 step id，而不是只说"不存在"。"""
    issues = _check(
        [
            Step(id="t1", tool=PRICES_TOOL, args={"thscode": "{{T2.data.item[0].thscode}}"}),
            Step(id="t2", tool=SEARCH_TOOL),
        ]
    )
    assert issues and "大小写" in issues[0] and "t2" in issues[0], issues


def test_case_variant_self_reference_is_named_as_self() -> None:
    """R3：`{{T1.x}}` 指向当前步的 case 变体，提示的必须是"自身"，不能让模型去写 t1。"""
    issues = _check([Step(id="t1", tool=PRICES_TOOL, args={"thscode": "{{T1.data.item[0].thscode}}"})])
    assert issues and "自身" in issues[0] and "t1" in issues[0], issues


def test_ancestors_includes_self_only_on_cycle() -> None:
    """R3 依赖的闭包语义：无环时不含自身，成环时包含自身。"""
    from jagent.pes.reference_check import _ancestors

    cyclic = _frozen(
        Step(id="t1", tool=SEARCH_TOOL, depends_on=("t2",)),
        Step(id="t2", tool=SEARCH_TOOL, depends_on=("t1",)),
    )
    assert "t1" in _ancestors(cyclic, "t1")
    acyclic = _frozen(Step(id="t1", tool=SEARCH_TOOL), Step(id="t2", tool=SEARCH_TOOL, depends_on=("t1",)))
    assert "t2" not in _ancestors(acyclic, "t2")


def test_pipeline_rejects_mutual_reference_cycle(tmp_path: Path) -> None:
    """R3：双方都只靠引用、不写 depends_on，自动补依赖后成环也要在计划期拒。"""
    bad = {
        "kind": "plan",
        "rationale": "互相引用",
        "tasks": [
            {"key": "t1", "capability": "fs_write", "args": {"path": "{{t2.data}}", "content": "x"}, "depends_on": []},
            {"key": "t2", "capability": "fs_read", "args": {"path": "{{t1.data}}"}, "depends_on": []},
        ],
    }
    good_plan = {
        "kind": "plan",
        "rationale": "写一个文件",
        "tasks": [{"key": "t1", "capability": "fs_write", "args": {"path": "b.txt", "content": "x"}, "depends_on": []}],
    }
    summary = {
        "conclusion": "已写入 b.txt。",
        "reasons": [{"text": "写入通过读回校验", "kind": "sourced", "ref": "step:t1"}],
    }
    app = build_pes(tmp_path, model=ScriptedModel([bad, good_plan, summary]), with_mcp=False)
    try:
        client = TestClient(create_app(app))
        run_id = client.post("/chat", json={"text": "写文件", "session_id": "r3_mutual"}).json()["run_id"]
        events = app.store.read(run_id=run_id)
        rejected = [event for event in events if event.type.value == "plan.rejected"]
        assert rejected, "互相引用必须落 plan.rejected"
        issue = rejected[0].payload["issues"][0]
        assert issue["code"] == "reference" and "下游" in issue["detail"], issue
        assert events[-1].type.value == "run.completed"
    finally:
        app.close()


def test_freeze_adds_dependency_for_later_reference(tmp_path: Path) -> None:
    """R3 配套：后定义步被引用时，freeze 补依赖后仍应通过校验（不误拒）。"""
    from jagent.pes.planning import freeze
    from jagent.pes.types import PlanDraft, TaskDraft

    app = build_pes(tmp_path, with_mcp=False)
    try:
        draft = PlanDraft(
            tasks=(
                TaskDraft(key="t1", capability="fs_write", args={"path": "{{t2.data.path}}", "content": "x"}),
                TaskDraft(key="t2", capability="fs_write", args={"path": "a.txt", "content": "y"}),
            ),
            rationale="先定义引用，再定义被引用",
        )
        frozen = freeze(draft, app.catalog, tool_snapshot=(), tool_snapshot_hash="")
        steps = {step.id: step for step in frozen.steps}
        assert "t2" in steps["t1"].depends_on, steps["t1"].depends_on
        assert check_references(frozen, {}, {}) == []
    finally:
        app.close()


def test_non_reference_braces_are_ignored() -> None:
    """R7：`{{title}}` / `{{ 1 + 2 }}` 不是跨步引用，不校验、不补依赖。"""
    from jagent.pes.reference_path import find_references, referenced_keys

    assert find_references("{{title}}") == []
    assert find_references("{{ 1 + 2 }}") == []
    assert referenced_keys({"a": "{{title}}", "b": "{{t1.x}}"}) == {"t1"}
    issues = _check(
        [
            Step(id="t1", tool=SEARCH_TOOL),
            Step(id="t2", tool=PRICES_TOOL, args={"thscode": "{{title}}"}, depends_on=("t1",)),
        ]
    )
    assert issues == [], issues


def test_empty_plan_and_missing_schemas_are_accepted() -> None:
    """R7：空计划、没有结构可校验时都放行（校验是加速器，不是新事实源）。"""
    assert check_references(_frozen(), {}, {}) == []
    plan = _frozen(
        Step(id="t1", tool=PRICES_TOOL, args={"thscode": "{{t2.data}}"}, depends_on=("t2",)),
        Step(id="t2", tool=SEARCH_TOOL),
    )
    assert check_references(plan, {}, {}) == []


def test_reference_issues_carry_code_shape() -> None:
    """`plan.rejected` 的 issues 统一 `{code, detail}`（引用类 code="reference"）。"""
    plan = _frozen(
        Step(id="t1", tool=SEARCH_TOOL),
        Step(id="t2", tool=PRICES_TOOL, args={"thscode": "{{t1.data.nope}}"}, depends_on=("t1",)),
    )
    issues = reference_issues(plan, {SEARCH_TOOL: SEARCH_SCHEMA}, {PRICES_TOOL: PRICES_SPEC})
    assert issues, "缺字段必须被拒"
    assert issues[0]["code"] == "reference", issues[0]
    assert "nope" in issues[0]["detail"], issues[0]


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


def test_container_into_scalar_is_rejected() -> None:
    """Y1：容器 → 标量是结构性错配（coerce 不会拆容器），计划期拒。"""
    issues = _check(
        [
            Step(id="t1", tool=SEARCH_TOOL),
            Step(
                id="t2",
                tool=PRICES_TOOL,
                args={"limit": "{{t1.data}}"},
                depends_on=("t1",),
            ),
        ]
    )
    assert issues and "需要 integer" in issues[0], issues


def test_prediction_layer_is_separable(monkeypatch) -> None:
    """Y1 可整层关闭：关掉后容器→标量不再拒，但结构层错误仍然拒。"""
    from jagent.pes import reference_check

    structure_issues = _check(
        [
            Step(id="t1", tool=SEARCH_TOOL),
            Step(id="t2", tool=PRICES_TOOL, args={"limit": "{{t1.data.nope}}"}, depends_on=("t1",)),
        ]
    )
    assert structure_issues and "可用字段" in structure_issues[0], structure_issues

    monkeypatch.setattr(reference_check, "_prediction_issues", lambda *args, **kwargs: [])
    prediction_only = _check(
        [
            Step(id="t1", tool=SEARCH_TOOL),
            Step(id="t2", tool=PRICES_TOOL, args={"limit": "{{t1.data}}"}, depends_on=("t1",)),
        ]
    )
    assert prediction_only == [], prediction_only


def test_string_into_integer_is_deferred() -> None:
    """Y1：`string → integer` 可能被 coerce_to_schema 修好，计划期不能拒（单调性）。"""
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
    assert issues == [], issues


def test_container_into_nullable_integer_is_rejected() -> None:
    """Y1：声明类型是联合列表时，也只看容器/标量类别，不能被静默跳过。"""
    nullable_spec = ToolSpec(
        name=PRICES_TOOL,
        version="1",
        args_schema={
            "type": "object",
            "properties": {"limit": {"type": ["integer", "null"]}},
        },
    )
    plan = _frozen(
        Step(id="t1", tool=SEARCH_TOOL),
        Step(id="t2", tool=PRICES_TOOL, args={"limit": "{{t1.data}}"}, depends_on=("t1",)),
    )
    issues = check_references(plan, {SEARCH_TOOL: SEARCH_SCHEMA}, {PRICES_TOOL: nullable_spec})
    assert issues and "需要" in issues[0] and "integer" in issues[0], issues


def test_quoted_dotted_key_passes_structure_check_and_missing_variant_is_rejected() -> None:
    """阶段一与阶段二共用引用段：带点文件名应作为一个完整键校验。"""
    tool = "code_runner"
    schema = {
        "type": "object",
        "properties": {
            "output_files": {
                "type": "object",
                "properties": {"outputs/green-sketch-apis.md": {"type": "string"}},
            }
        },
    }
    good = _frozen(
        Step(id="t1", tool=tool),
        Step(
            id="t2",
            tool="fs.write",
            args={"content": "{{t1.output_files['outputs/green-sketch-apis.md']}}"},
            depends_on=("t1",),
        ),
    )
    assert check_references(good, {tool: schema}, {}) == []

    bad = _frozen(
        Step(id="t1", tool=tool),
        Step(
            id="t2",
            tool="fs.write",
            args={"content": "{{t1.output_files['outputs/missing.md']}}"},
            depends_on=("t1",),
        ),
    )
    issues = check_references(bad, {tool: schema}, {})
    assert issues and "outputs/missing.md" in issues[0], issues


def test_malformed_quoted_reference_is_rejected_at_planning() -> None:
    plan = _frozen(
        Step(id="t1", tool="fs.read"),
        Step(id="t2", tool="fs.write", args={"content": "{{t1.output_files['unterminated]}}"}, depends_on=("t1",)),
    )
    issues = check_references(plan, {}, {})
    assert issues and "语法" in issues[0], issues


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


def test_learned_schema_does_not_reject_at_plan_time(tmp_path: Path) -> None:
    """学到的结构只做提示：即使引用了一个"学到但没出现"的字段，也不在计划期拒绝。

    它来自一次观测，缺字段很常见；硬判定会把合法计划拒掉（P0-2）。
    声明式（厂商 outputSchema）的校验另见 `test_missing_field_lists_available`。
    """
    (tmp_path / "observed_schemas.json").write_text(
        json.dumps(
            {
                "tools": {
                    "fs.write": {
                        "schema": {
                            "type": "object",
                            "properties": {"ok": {"type": "boolean"}, "data": {"type": "object"}},
                            "required": ["ok"],
                        }
                    }
                }
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    app = build_pes(tmp_path, model=ScriptedModel([BAD_PLAN, BAD_PLAN, BAD_PLAN]), with_mcp=False)
    try:
        client = TestClient(create_app(app))
        reply = client.post("/chat", json={"text": "写再读", "session_id": "w2"}).json()
        events = app.store.read(run_id=reply["run_id"])
        rejected = [event for event in events if event.type.value == "plan.rejected"]
        assert not rejected, "学到的结构不该在计划期拒绝"
        assert [event for event in events if event.type.value == "step.finished"], "应当进入执行"
    finally:
        app.close()


def test_referenced_keys_walks_nested_args() -> None:
    """P0-1 回归：参数是 dict/list 时也必须找出引用（之前只处理 str → 死代码）。"""
    from jagent.pes.reference_path import referenced_keys

    args = {"a": "{{t1.x}}", "b": ["{{t2.y}}", 1], "c": {"d": "{{t3.z}}"}}
    assert referenced_keys(args) == {"t1", "t2", "t3"}


def test_to_steps_adds_dependency_for_reference(tmp_path: Path) -> None:
    """P0-1：引用一个没有 depends_on 的步，冻结时也要补出依赖（否则执行顺序错）。"""
    from jagent.pes.planning import to_steps
    from jagent.pes.types import PlanDraft, TaskDraft

    app = build_pes(tmp_path, with_mcp=False)
    try:
        draft = PlanDraft(
            tasks=(
                TaskDraft(key="t1", capability="fs_write", args={"path": "a.txt", "content": "x"}),
                TaskDraft(key="t2", capability="fs_read", args={"path": "{{t1.data.path}}"}),
            ),
            rationale="引用但没写依赖",
        )
        steps = {step.id: step for step in to_steps(draft, app.catalog)}
        assert "t1" in steps["t2"].depends_on, steps["t2"].depends_on
    finally:
        app.close()
