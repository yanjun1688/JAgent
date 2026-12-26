"""Wave 1 TDD：跨会话用户长期记忆（user_id 隔离、显式记住、后台提炼与 HTTP API）。"""

from __future__ import annotations

import json
from pathlib import Path

from fastapi.testclient import TestClient

from jagent.pes.model import ScriptedModel
from jagent.pes.pipeline import RequestSpec
from jagent.pes.user_memory import UserMemoryStore, detect_explicit_memory, extract_memory_candidates
from jagent.pes.wiring import build_pes, create_app


def test_user_memory_store_isolation_dedup_and_bounded_retrieval(tmp_path: Path) -> None:
    store = UserMemoryStore(tmp_path / "user_memory.json")

    a1 = store.add("我的 Apifox 主项目 ID 是 5928245", user_id="user_a", kind="semantic", tags=("apifox",))
    a2 = store.add("我的   Apifox 主项目 ID 是 5928245", user_id="user_a", kind="semantic", tags=("apifox",))
    assert a1.id == a2.id
    assert len(store.list_items("user_a")) == 1

    store.add("这是一条待确认的建议，不应注入", user_id="user_a", status="pending")
    store.add("这是一条被忽略的记忆，不应注入", user_id="user_a", status="dismissed")
    store.add("user_b 的私密项目 999999", user_id="user_b", status="active")

    prompt_a = store.retrieve_for_prompt("user_a", "用 Apifox 查接口")
    assert "5928245" in prompt_a
    assert "待确认" not in prompt_a
    assert "被忽略" not in prompt_a
    assert "999999" not in prompt_a

    # 有界截断验证
    for idx in range(12):
        store.add(f"长期约定编号 {idx}：" + ("X" * 180), user_id="user_c", status="active")
    bounded = store.retrieve_for_prompt("user_c", "约定", max_chars=500, limit=12)
    assert len(bounded) <= 500
    assert bounded != ""


def test_explicit_memory_in_chat_persists_and_injects_into_next_session(tmp_path: Path) -> None:
    assert detect_explicit_memory("记住：汇报结论必须附带核验标记") == "汇报结论必须附带核验标记"
    assert detect_explicit_memory("帮我查一下今天天气") is None

    plan_list = {
        "kind": "plan",
        "rationale": "列目录",
        "tasks": [{"key": "t1", "capability": "fs_list", "args": {"path": "."}, "depends_on": []}],
    }
    sum_ok = {"conclusion": "已完成。", "reasons": [{"text": "列目录", "kind": "sourced", "ref": "step:t1"}]}
    model = ScriptedModel([plan_list, sum_ok, plan_list, sum_ok])
    app = build_pes(tmp_path, model=model, with_mcp=False)
    try:
        out_a = app.pipeline.handle(
            RequestSpec(
                text="记住：所有分析报告必须优先用中文表格展示",
                session_id="sess_a",
                request_id="req_a",
                user_id="alice",
            )
        )
        assert out_a.status == "completed"

        # 开一个全新会话 sess_b（同一 user_id="alice"），验证跨会话记忆自动进 Planning 围栏
        out_b = app.pipeline.handle(
            RequestSpec(
                text="列出当前工作区目录",
                session_id="sess_b",
                request_id="req_b",
                user_id="alice",
            )
        )
        assert out_b.status == "completed"
        planning_prompt_b = model.calls[2][1]
        assert "<user_memory " in planning_prompt_b
        assert "中文表格展示" in planning_prompt_b

        # 换另一个用户 bob，绝不能看到 alice 的记忆
        assert app.user_memory is not None
        assert app.user_memory.retrieve_for_prompt("bob", "表格") == ""
    finally:
        app.close()


def test_extract_memory_candidates_and_approve_lifecycle(tmp_path: Path) -> None:
    model = ScriptedModel(
        [
            json.dumps(
                {
                    "memories": [
                        {"kind": "semantic", "content": "用户偏好结论末尾附带下一步建议", "tags": ["格式偏好"]},
                        {"kind": "episodic", "content": "排查超时先检查环境变量 BASE_URL", "tags": ["排障"]},
                    ]
                },
                ensure_ascii=False,
            )
        ]
    )
    candidates = extract_memory_candidates(model, "帮我分析为什么接口超时", "检查发现缺少 BASE_URL，已给出修复建议。")
    assert len(candidates) == 2
    assert model.thinking_modes == ["disabled"]

    store = UserMemoryStore(tmp_path / "user_memory.json")
    pending = store.add(
        candidates[0]["content"],
        kind=candidates[0]["kind"],
        tags=candidates[0]["tags"],
        source="auto_extracted",
        status="pending",
    )
    assert store.retrieve_for_prompt("default", "格式") == ""

    approved = store.approve(pending.id)
    assert approved.status == "active"
    assert "下一步建议" in store.retrieve_for_prompt("default", "格式")


def test_memory_http_api_crud_and_settings(tmp_path: Path) -> None:
    app = build_pes(tmp_path, model=ScriptedModel([]), with_mcp=False)
    try:
        client = TestClient(create_app(app))

        created = client.post(
            "/api/memory",
            json={"content": "默认使用 pytest 跑单测", "kind": "semantic", "tags": ["test"], "status": "pending"},
        )
        assert created.status_code == 201, created.text
        mem_id = created.json()["id"]

        listed = client.get("/api/memory").json()
        assert listed["pending_count"] == 1
        assert listed["items"][0]["id"] == mem_id

        assert client.post(f"/api/memory/{mem_id}/approve").json()["status"] == "active"
        assert client.put(f"/api/memory/{mem_id}", json={"content": "默认使用 uv run pytest"}).json()["content"] == (
            "默认使用 uv run pytest"
        )

        settings_res = client.put("/api/memory/settings", json={"auto_extract": True, "auto_approve": True})
        assert settings_res.status_code == 200
        assert settings_res.json()["auto_approve"] is True

        assert client.post(f"/api/memory/{mem_id}/dismiss").json()["status"] == "dismissed"
        assert client.delete(f"/api/memory/{mem_id}").json()["deleted"] is True
        assert client.delete(f"/api/memory/{mem_id}").status_code == 404
        assert client.post("/api/memory", json={"content": "  "}).status_code == 400
    finally:
        app.close()
