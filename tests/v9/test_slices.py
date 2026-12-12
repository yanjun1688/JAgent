"""剩余半成品收口：H3 规则快路径、H5 范式拒绝、V3 写回白名单、V5 产物端点、S4 假旋钮。"""

from __future__ import annotations

import dataclasses
import shutil
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from jagent.pes import config as config_module
from jagent.pes.planning import check_draft
from jagent.pes.state import PesState, WritebackError, target_allowed
from jagent.pes.contracts import ToolSpec
from jagent.pes.types import Capability, PlanDraft, TaskDraft
from jagent.pes.wiring import build_pes, create_app


def test_rules_are_optional_and_loaded(tmp_path: Path) -> None:
    """H3：默认不启用；写了 rules.toml 才生效。"""
    assert config_module.load_config().pes_rules == ()

    root = tmp_path / "config"
    shutil.copytree(Path(config_module.__file__).parent / "config", root)
    (root / "rules.toml").write_text(
        '[[rule]]\nwhen = "contains:列出"\nuse = "fs.list"\n[rule.args]\npath = "."\n',
        encoding="utf-8",
    )
    config = config_module.load_config(root)
    assert config.pes_rules and config.pes_rules[0]["use"] == "fs.list"


def test_unsupported_paradigm_is_rejected_at_plan_time() -> None:
    """H5：`bounded`/`agent` 不可执行，计划期直接拒绝，不静默当 flow 跑。"""

    class _Catalog:
        def canonical_name(self, name: str) -> str:
            return name

        def maybe(self, name: str) -> object:
            return SimpleNamespace(name=name, paradigm="bounded")

    draft = PlanDraft(
        tasks=(TaskDraft(key="t1", capability="x", args={}),),
        rationale="bounded",
    )
    issues = check_draft(draft, _Catalog(), max_steps=8)  # type: ignore[arg-type]
    assert issues and issues[0]["code"] == "unsupported_paradigm", issues


def test_writeback_whitelist_is_content_status_only(tmp_path: Path) -> None:
    """V3：`kv/*` 没人用，就别让白名单看起来支持它。"""
    assert target_allowed("content_status") is True
    assert target_allowed("kv/anything") is False

    state = PesState(tmp_path / "m.db")
    try:
        with pytest.raises(WritebackError):
            state.commit("req_1", "kv/anything", {"a": 1})
    finally:
        state.close()


def test_artifact_endpoint_serves_and_404s(tmp_path: Path) -> None:
    """V5：产物正文可读；非法 id 是 404 不是 500。"""
    app = build_pes(tmp_path, with_mcp=False)
    try:
        client = TestClient(create_app(app))
        ref = app.artifacts.put_text("hello artifact")
        assert client.get(f"/requests/r1/artifacts/{ref.artifact_id}").text == "hello artifact"
        assert client.get("/requests/r1/artifacts/not-a-sha").status_code == 404
    finally:
        app.close()


def test_capability_has_no_dead_timeout_knob() -> None:
    """S4：`timeout_s` 从未被消费，已从 Capability 删除。"""
    assert "timeout_s" not in {field.name for field in dataclasses.fields(Capability)}


def test_capability_output_schema_carries_declared_structure() -> None:
    """厂商声明的 outputSchema 必须进能力描述（模型据此写跨步引用）。"""
    from jagent.pes.providers import _output_schema

    spec = ToolSpec(
        name="demo.tool",
        version="1",
        args_schema={},
        observations=("ok", "data"),
        observations_schema={
            "type": "object",
            "properties": {
                "ok": {"type": "boolean"},
                "data": {"type": "object", "properties": {"thscode": {"type": "string"}}},
            },
        },
    )
    out = _output_schema(spec)
    assert out["properties"]["ok"]["type"] == "boolean"
    assert out["properties"]["data"]["properties"]["thscode"]["type"] == "string"


def test_capability_output_schema_is_empty_when_undeclared() -> None:
    """没声明就只给观测名，不猜结构。"""
    from jagent.pes.providers import _output_schema

    spec = ToolSpec(name="demo.tool", version="1", args_schema={}, observations=("ok", "data"))
    assert _output_schema(spec)["properties"] == {"ok": {}, "data": {}}


def test_capability_block_keeps_large_output_schema() -> None:
    """R1：能力块预算拉大后，深/大 outputSchema 不会被截断（1M 上下文时代）。"""
    from jagent.pes.capability import CapabilityCatalog
    from jagent.pes.harness.registry import ToolBundle, ToolRegistry
    from jagent.pes.planning import _capability_block
    from jagent.pes.providers import LocalToolProvider

    big = "x" * 60_000
    spec = ToolSpec(
        name="big.tool",
        version="1",
        args_schema={"type": "object", "properties": {}},
        observations=("data",),
        observations_schema={
            "type": "object",
            "properties": {"data": {"type": "string", "description": big}},
        },
    )
    registry = ToolRegistry([ToolBundle(spec, lambda **kw: None)])
    catalog = CapabilityCatalog.from_providers([LocalToolProvider(registry)])
    block = _capability_block(catalog)
    assert len(block) > 60_000, len(block)
    assert big[:200] in block
