"""Wave 2 TDD：程序性记忆 / 可复用技能 SOP（Skills）与一键工作台集成测试。"""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from jagent.pes.model import ScriptedModel
from jagent.pes.pipeline import RequestSpec
from jagent.pes.skills import SkillStore
from jagent.pes.wiring import build_pes, create_app


def test_skill_store_builtins_custom_crud_and_user_isolation(tmp_path: Path) -> None:
    store = SkillStore(tmp_path / "skills.json")

    builtins = store.list_skills("alice")
    assert any(s.id == "builtin_apifox_pytest" and s.builtin and s.enabled for s in builtins)
    assert any(s.id == "builtin_stock_compare" and s.builtin and s.enabled for s in builtins)

    # 内置技能可停用，不可删除
    disabled = store.update("builtin_apifox_pytest", user_id="alice", enabled=False)
    assert disabled.enabled is False
    assert all(s.id != "builtin_apifox_pytest" for s in store.list_skills("alice", enabled_only=True))
    assert any(s.id == "builtin_apifox_pytest" for s in store.list_skills("bob", enabled_only=True))

    with pytest.raises(ValueError):
        store.delete("builtin_apifox_pytest", user_id="alice")

    # 自定义技能按用户隔离
    custom = store.create(
        name="周报汇总",
        description="汇总本周日志",
        triggers=("周报", "weekly"),
        instructions="1. 读日志；2. 总结",
        recommended_capabilities=("fs_list",),
        user_id="alice",
    )
    assert any(s.id == custom.id for s in store.list_skills("alice"))
    assert all(s.id != custom.id for s in store.list_skills("bob"))

    sop_text, caps = store.match_for_query("alice", "帮我生成本周周报")
    assert "周报汇总" in sop_text
    assert "fs_list" in caps
    assert store.match_for_query("alice", "无关闲聊今天天气")[0] == ""


def test_skill_matching_injects_sop_into_planning_fence(tmp_path: Path) -> None:
    plan_list = {
        "kind": "plan",
        "rationale": "列目录",
        "tasks": [{"key": "t1", "capability": "fs_list", "args": {"path": "."}, "depends_on": []}],
    }
    sum_ok = {"conclusion": "已完成。", "reasons": [{"text": "列目录", "kind": "sourced", "ref": "step:t1"}]}
    model = ScriptedModel([plan_list, sum_ok, plan_list, sum_ok])
    app = build_pes(tmp_path, model=model, with_mcp=False)
    try:
        # 命中内置技能 builtin_stock_compare 的触发词（对比 / 行情）
        out_hit = app.pipeline.handle(
            RequestSpec(text="帮我对比两只股票近 20 日行情", session_id="s1", request_id="r1")
        )
        assert out_hit.status == "completed"
        assert "<skill_sop " in model.calls[0][1]
        assert "A 股行情对比快报" in model.calls[0][1]

        # 未命中任何触发词：不注入无关 SOP 噪音
        out_miss = app.pipeline.handle(RequestSpec(text="列出当前目录", session_id="s2", request_id="r2"))
        assert out_miss.status == "completed"
        assert "<skill_sop " not in model.calls[2][1]
    finally:
        app.close()


def test_skills_http_api_crud(tmp_path: Path) -> None:
    app = build_pes(tmp_path, model=ScriptedModel([]), with_mcp=False)
    try:
        client = TestClient(create_app(app))
        listed = client.get("/api/skills").json()
        assert len(listed["items"]) >= 2

        created = client.post(
            "/api/skills",
            json={
                "name": "日志排障",
                "description": "排查错误日志",
                "triggers": ["报错", "error"],
                "instructions": "1. list logs; 2. read error",
                "recommended_capabilities": ["fs_list", "fs_read"],
            },
        )
        assert created.status_code == 201, created.text
        sid = created.json()["id"]

        assert client.put(f"/api/skills/{sid}", json={"enabled": False}).json()["enabled"] is False
        assert client.delete("/api/skills/builtin_apifox_pytest").status_code == 400
        assert client.delete(f"/api/skills/{sid}").json()["deleted"] is True
        assert client.delete(f"/api/skills/{sid}").status_code == 404
        assert client.post("/api/skills", json={"name": "", "instructions": ""}).status_code == 400
    finally:
        app.close()
