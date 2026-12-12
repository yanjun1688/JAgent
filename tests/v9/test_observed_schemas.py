"""W1 输出结构学习：把真实观测变成 Planning 可用的 schema。

三条边界：学到的结构只做提示（不加后置条件）、数组取首/中/尾并集、
缺任一元素的键不算 required。
"""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from jagent.pes.contracts import ToolSpec
from jagent.pes.harness.observed_schemas import (
    ObservedSchemaStore,
    infer_observation_schema,
)
from jagent.pes.harness.registry import ToolBundle, ToolRegistry
from jagent.pes.model import ScriptedModel
from jagent.pes.wiring import build_pes, create_app

PLAN = {
    "kind": "plan",
    "rationale": "写一个文件",
    "tasks": [{"key": "t1", "capability": "fs_write", "args": {"path": "w1.txt", "content": "x"}, "depends_on": []}],
}
SUMMARY = {
    "conclusion": "已写入。",
    "reasons": [{"text": "写入通过读回校验", "kind": "sourced", "ref": "step:t1"}],
}


def test_infer_object_and_array() -> None:
    schema = infer_observation_schema({"ok": True, "data": {"item": [{"thscode": "600519.SH", "n": 1}]}})
    assert schema["type"] == "object"
    assert schema["properties"]["ok"] == {"type": "boolean"}
    data = schema["properties"]["data"]
    assert data["type"] == "object"
    items = data["properties"]["item"]["items"]
    assert items["properties"]["thscode"] == {"type": "string"}
    assert items["properties"]["n"] == {"type": "integer"}


def test_infer_marks_optional_keys_as_not_required() -> None:
    """数组元素结构不一致：只在部分元素出现的键不进 required。"""
    schema = infer_observation_schema({"item": [{"date": "x", "date_ms": 1}, {"date": "y"}]})
    items = schema["properties"]["item"]["items"]
    assert items["required"] == ["date"], items
    assert set(items["properties"]) == {"date", "date_ms"}


def test_infer_empty_array_is_free_items() -> None:
    schema = infer_observation_schema({"item": []})
    assert schema["properties"]["item"]["items"] == {}


def test_store_round_trip(tmp_path: Path) -> None:
    path = tmp_path / "observed_schemas.json"
    store = ObservedSchemaStore(path)
    store.record("demo.tool", {"ok": True, "data": {"n": 1}})
    assert path.is_file()

    reloaded = ObservedSchemaStore(path)
    assert reloaded.get("demo.tool") == store.get("demo.tool")
    assert "demo.tool" in reloaded.describe()


def test_apply_to_only_fills_missing_schema(tmp_path: Path) -> None:
    """已有声明的工具不动；没有声明的补上；没学过的保持原样。"""
    declared = ToolSpec(
        name="a.declared",
        version="1",
        args_schema={"type": "object", "properties": {}},
        observations_schema={"type": "object", "properties": {"ok": {}}},
    )
    missing = ToolSpec(
        name="b.missing",
        version="1",
        args_schema={"type": "object", "properties": {}},
    )
    unknown = ToolSpec(
        name="c.unknown",
        version="1",
        args_schema={"type": "object", "properties": {}},
    )
    registry = ToolRegistry(
        [
            ToolBundle(declared, lambda **kw: None),
            ToolBundle(missing, lambda **kw: None),
            ToolBundle(unknown, lambda **kw: None),
        ]
    )

    store = ObservedSchemaStore(tmp_path / "s.json")
    store.record("b.missing", {"ok": True})

    enriched = store.apply_to(registry)
    assert enriched.get("a.declared").observations_schema == declared.observations_schema
    assert enriched.get("b.missing").observations_schema == store.get("b.missing")
    assert enriched.get("c.unknown").observations_schema is None
    # 学到的结构不是合同：后置条件不能被偷偷加上
    assert enriched.get("b.missing").postconditions == missing.postconditions


def test_run_learns_observation_schema(tmp_path: Path) -> None:
    """真跑一次本地工具后，数据根里应当出现它的返回结构。"""
    app = build_pes(tmp_path, model=ScriptedModel([PLAN, SUMMARY]), with_mcp=False)
    try:
        client = TestClient(create_app(app))
        client.post("/chat", json={"text": "写文件", "session_id": "w1"})
        assert "fs.write" in app.pipeline.deps.observed_schemas.tools(), app.pipeline.deps.observed_schemas.tools()
        schema = app.pipeline.deps.observed_schemas.get("fs.write")
        assert schema and schema["type"] == "object"
        assert (tmp_path / "observed_schemas.json").is_file()
    finally:
        app.close()


def test_describe_is_bounded(tmp_path: Path) -> None:
    """提示词有界：工具数封顶、单条超长加省略号（半截 JSON 会误导模型）。"""
    store = ObservedSchemaStore(tmp_path / "s.json")
    for index in range(30):
        store.record(f"tool.{index}", {f"k{item}": item for item in range(80)})
    text = store.describe()
    assert len(text.splitlines()) <= store.MAX_TOOLS
    assert "…" in text
