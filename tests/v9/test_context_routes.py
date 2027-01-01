"""DSH 上下文 HTTP 路由与业务调用点集成测试。"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from jagent.pes.context.models import PromptSection
from jagent.pes.context.registry import render_prompt
from jagent.pes.ports import ModelReply
from jagent.pes.wiring import build_pes, create_app


class _FakeModel:
    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []

    def complete(
        self,
        *,
        system: str,
        prompt: str,
        temperature: float = 0.0,
        thinking: str | None = None,
    ) -> ModelReply:
        self.calls.append({"system": system, "prompt": prompt, "temperature": temperature, "thinking": thinking})
        return ModelReply(
            text=json.dumps(
                {
                    "plain_summary": "模拟根因总结",
                    "blast_radius": "single-service",
                    "root_causes": [{"rank": 1, "cause": "port timeout", "confidence": 0.9, "evidence": "probe failed"}],
                    "proposed_runbook": {"runbook_id": "health_check", "params": {}, "reason": "verify"},
                },
                ensure_ascii=False,
            )
        )


def test_context_routes_fail_closed_for_unknown_session(tmp_path: Path) -> None:
    app = build_pes(tmp_path, model=_FakeModel(), with_mcp=False)
    client = TestClient(create_app(app))

    assert client.get("/api/context/sessions").json() == {"sessions": []}
    assert client.get("/api/context/sessions/missing-session/inspect").status_code == 404
    assert client.post("/api/context/sessions/missing-session/compact").status_code == 404


def test_api_studio_compliance_and_incident_record_dsh_context(tmp_path: Path) -> None:
    fake_model = _FakeModel()
    app = build_pes(tmp_path, model=fake_model, with_mcp=False)
    client = TestClient(create_app(app))

    proj = client.post("/api/studio/projects", json={"name": "Demo", "base_url": "http://127.0.0.1:9999"}).json()
    pid = proj["id"]
    spec_text = json.dumps(
        {
            "openapi": "3.0.3",
            "info": {"title": "Demo", "version": "1.0.0"},
            "paths": {"/health": {"get": {"operationId": "health", "responses": {"200": {"description": "ok"}}}}},
        }
    )
    assert client.post(f"/api/studio/projects/{pid}/import-spec", json={"content": spec_text}).status_code == 200
    assert client.post(f"/api/studio/projects/{pid}/compliance").status_code == 200

    session_id = f"api_studio:{pid}"
    sessions = client.get("/api/context/sessions").json()["sessions"]
    assert any(s["session_id"] == session_id for s in sessions)

    inspected = client.get(f"/api/context/sessions/{session_id}/inspect").json()
    assert inspected["requests_count"] >= 1
    assert inspected["latest_prefix_hash"]
    assert inspected["total_tokens_est"] > 0
    assert any(sec["name"] == "role:compliance_audit" for sec in inspected["sections"])

    assert app.ops_store is not None and app.incident_engine is not None
    ws = tmp_path / "sut"
    ws.mkdir()
    (ws / "docker-compose.yml").write_text("services:\n  api:\n    image: alpine\n", encoding="utf-8")
    svc_id = client.post(
        "/api/ops/services",
        json={"name": "demo-api", "workspace_path": str(ws), "health_url": "http://127.0.0.1:9999/healthz"},
    ).json()["service_id"]
    inc = app.incident_engine.create_incident(svc_id, title="test")
    app.incident_engine.investigate(inc.incident_id)

    ops_session = f"ops_incident:{svc_id}"
    ops_inspected = client.get(f"/api/context/sessions/{ops_session}/inspect").json()
    assert ops_inspected["requests_count"] >= 1
    assert any(sec["name"] == "role:incident_analysis" for sec in ops_inspected["sections"])

    compact_resp = client.post(f"/api/context/sessions/{ops_session}/compact")
    assert compact_resp.status_code == 200
    assert compact_resp.json()["session_id"] == ops_session


def test_prompt_section_interpolate_false_preserves_literal_json_braces() -> None:
    sec = PromptSection(name="json_role", order=100, template='输出格式：{"a": {"b": 1}}', interpolate=False)
    rendered = render_prompt([sec], {})
    assert '{"a": {"b": 1}}' in rendered.system_prompt


def test_context_compact_route_returns_summary_when_compaction_actually_happens(tmp_path: Path) -> None:
    class _ShortSummaryModel:
        def complete(self, **kwargs: Any) -> ModelReply:
            return ModelReply(text="简短摘要")

    app = build_pes(tmp_path, model=_ShortSummaryModel(), with_mcp=False)
    client = TestClient(create_app(app))
    assert app.copilot_engine is not None and app.context_log_store is not None
    sid = app.copilot_engine.create_session("压缩接口测试")["session_id"]
    for i in range(6):
        app.context_log_store.append(sid, "turn/user", {"content": f"历史问题 {i} " + ("x" * 120)})
        app.context_log_store.append(sid, "turn/assistant", {"content": f"历史回答 {i} " + ("y" * 120)})

    resp = client.post(f"/api/context/sessions/{sid}/compact")
    assert resp.status_code == 200
    body = resp.json()
    assert body["session_id"] == sid
    assert body["compacted"] is True
    assert body["summary"] == "简短摘要"
    assert body["compacted_events"] == 8
    assert body["tokens_saved_est"] > 0

    # The compact endpoint must not leave an unclosed compaction lifecycle.
    kinds = [event.kind for event in app.context_log_store.read_events(sid)]
    assert kinds.count("compaction/start") == 1
    assert kinds.count("compaction/summary") == 1
    assert kinds.count("compaction/end") == 1

    # A second manual compaction has nothing left above the keep-tail budget.
    again = client.post(f"/api/context/sessions/{sid}/compact")
    assert again.status_code == 200
    assert again.json()["compacted"] is False
