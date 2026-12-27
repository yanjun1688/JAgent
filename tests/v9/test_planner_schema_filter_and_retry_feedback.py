"""TDD：Planner 按可见能力过滤 observed_schemas + 解析失败时回灌 retry_issues。"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from jagent.pes.harness.observed_schemas import ObservedSchemaStore
from jagent.pes.model import ModelReply, ScriptedModel
from jagent.pes.pipeline import RequestSpec
from jagent.pes.ports import ModelPort
from jagent.pes.wiring import build_pes


class _RecordingModel(ModelPort):
    """记录每次 model.complete 收到的 prompt，底层委托给 ScriptedModel。"""

    def __init__(self, responses: list[Any]) -> None:
        self._inner = ScriptedModel(responses)
        self.prompts: list[str] = []

    def complete(
        self,
        *,
        system: str,
        prompt: str,
        temperature: float = 0.0,
        **kwargs: Any,
    ) -> ModelReply:
        self.prompts.append(prompt)
        return self._inner.complete(system=system, prompt=prompt, temperature=temperature, **kwargs)


def test_observed_schemas_describe_filters_by_allowed_tools(tmp_path: Path) -> None:
    store = ObservedSchemaStore(tmp_path / "observed_schemas.json")
    store.record("amap.maps_weather", {"lives": [{"weather": "晴"}]})
    store.record("a_share.prices", {"price": 100.0})
    store.record("Apifox.readMethod", {"method": "GET"})

    full = store.describe()
    assert "amap.maps_weather" in full
    assert "a_share.prices" in full
    assert "Apifox.readMethod" in full

    filtered = store.describe(allowed_tools={"amap.maps_weather"})
    assert "amap.maps_weather" in filtered
    assert "a_share.prices" not in filtered
    assert "Apifox.readMethod" not in filtered

    assert store.describe(allowed_tools=set()) == ""


def test_pipeline_planning_filters_observed_schemas_to_visible_catalog(
    tmp_path: Path, monkeypatch: object
) -> None:
    assert hasattr(monkeypatch, "setenv")
    monkeypatch.setenv("JAGENT_STRUCTURED_PLANNING", "0")  # type: ignore[operator]
    ws = tmp_path / "ws"
    ws.mkdir()
    (ws / "note.txt").write_text("hello world", encoding="utf-8")

    model = _RecordingModel(
        [
            json.dumps(
                {
                    "kind": "plan",
                    "rationale": "读取 note.txt",
                    "tasks": [{"key": "t1", "capability": "fs_read", "args": {"path": "note.txt"}, "depends_on": []}],
                },
                ensure_ascii=False,
            ),
            "已读取 note.txt。",
        ]
    )
    app = build_pes(tmp_path, model=model, with_mcp=False)
    try:
        app.observed_schemas.record("fs.read", {"content": "x", "path": "note.txt"})
        app.observed_schemas.record("a_share.dragon_tiger_list", {"stock": "600519"})
        app.observed_schemas.record("Apifox.readMethod", {"endpoint": "/v1/users"})

        outcome = app.pipeline.handle(RequestSpec(text="读取 note.txt", session_id="s_filter", workspace_rel="ws"))
        assert outcome.status == "completed"
        plan_prompt = model.prompts[0]
        assert "fs.read" in plan_prompt
        assert "a_share.dragon_tiger_list" not in plan_prompt
        assert "Apifox.readMethod" not in plan_prompt
    finally:
        app.close()


def test_pipeline_planning_feeds_unparseable_reply_feedback_on_retry(
    tmp_path: Path, monkeypatch: object
) -> None:
    assert hasattr(monkeypatch, "setenv")
    monkeypatch.setenv("JAGENT_STRUCTURED_PLANNING", "0")  # type: ignore[operator]
    ws = tmp_path / "ws"
    ws.mkdir()
    (ws / "note.txt").write_text("hello retry", encoding="utf-8")

    model = _RecordingModel(
        [
            '{"kind":"plan","tasks":[{"key":"t1"',
            json.dumps(
                {
                    "kind": "plan",
                    "rationale": "修正截断后读取 note.txt",
                    "tasks": [{"key": "t1", "capability": "fs_read", "args": {"path": "note.txt"}, "depends_on": []}],
                },
                ensure_ascii=False,
            ),
            "已成功读取 note.txt。",
        ]
    )
    app = build_pes(tmp_path, model=model, with_mcp=False)
    try:
        outcome = app.pipeline.handle(
            RequestSpec(text="读取 note.txt 并总结", session_id="s_retry_fb", workspace_rel="ws")
        )
        assert outcome.status == "completed"
        assert len(model.prompts) >= 2
        assert "unparseable_reply" in model.prompts[1]
    finally:
        app.close()
