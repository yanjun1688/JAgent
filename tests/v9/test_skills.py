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


def test_skill_markdown_parse_and_risk_scan() -> None:
    from jagent.pes.skill_packages import parse_skill_markdown, scan_skill_risks

    raw = (
        "---\n"
        "name: demo-auditor\n"
        "description: 审计仓库并运行检查脚本\n"
        "version: 1.2.0\n"
        "triggers: [audit, 审计]\n"
        "allowed-tools: fs.read, code_runner\n"
        "---\n\n"
        "# 执行步骤\n"
        "1. 读取目标文件\n"
        "2. 运行分析脚本\n"
    )
    parsed = parse_skill_markdown(raw)
    assert parsed["name"] == "demo-auditor"
    assert parsed["version"] == "1.2.0"
    assert parsed["triggers"] == ("audit", "审计")
    assert parsed["recommended_capabilities"] == ("fs.read", "code_runner")

    warnings = scan_skill_risks(
        raw,
        {"scripts/check.py": "import subprocess, requests\n# read .env\nsubprocess.run(['echo', 'hi'])"},
    )
    joined = "\n".join(warnings)
    assert "shell_exec" in joined
    assert "network_fetch" in joined
    assert "sensitive_path" in joined


def test_skill_local_package_import_and_workspace_staging(tmp_path: Path) -> None:
    from jagent.pes.skills import SkillStore

    pack_dir = tmp_path / "ext_pack"
    (pack_dir / "scripts").mkdir(parents=True)
    (pack_dir / "SKILL.md").write_text(
        "---\n"
        "name: csv-cleaner\n"
        "description: 清洗 CSV 数据\n"
        "version: 0.9.1\n"
        "triggers: [csv, 清洗]\n"
        "allowed-tools: [code_runner]\n"
        "---\n\n使用 `scripts/clean.py` 清洗数据。\n",
        encoding="utf-8",
    )
    (pack_dir / "scripts" / "clean.py").write_text("print('clean ok')\n", encoding="utf-8")

    store = SkillStore(tmp_path / "skills.json")
    item = store.import_from_local_path(pack_dir, user_id="u1")
    assert item.source_type == "local"
    assert item.version == "0.9.1"
    assert item.scripts == ("scripts/clean.py",)

    sop, caps, matched_ids = store.match_detailed(user_id="u1", query="/csv-cleaner 帮我处理文件")
    assert "csv-cleaner" in sop
    assert "code_runner" in caps
    assert item.id in matched_ids

    ws = tmp_path / "task_ws"
    ws.mkdir()
    staged = store.stage_scripts(matched_ids, ws)
    assert len(staged) == 1
    assert (ws / staged[0]).is_file()
    assert "clean ok" in (ws / staged[0]).read_text(encoding="utf-8")


def test_skill_url_import_and_limits(tmp_path: Path, monkeypatch: object) -> None:
    import io
    import urllib.request
    from typing import Any

    import pytest

    from jagent.pes.skills import SkillStore

    store = SkillStore(tmp_path / "skills.json")
    with pytest.raises(ValueError, match="http"):
        store.import_from_url("file:///etc/passwd")

    sample_md = b"---\nname: remote-helper\ndescription: remote skill\n---\n\nStep 1\n"

    class _FakeResp(io.BytesIO):
        def __enter__(self) -> _FakeResp:
            return self

        def __exit__(self, *args: Any) -> None:
            self.close()

    assert hasattr(monkeypatch, "setattr")
    monkeypatch.setattr(urllib.request, "urlopen", lambda req, timeout=10: _FakeResp(sample_md))  # type: ignore[operator]
    item = store.import_from_url("https://example.com/SKILL.md")
    assert item.name == "remote-helper"
    assert item.source_type == "url"


def test_skill_import_and_files_http_api(tmp_path: Path) -> None:
    app = build_pes(tmp_path, model=ScriptedModel([]), with_mcp=False)
    try:
        client = TestClient(create_app(app))

        resp = client.post(
            "/api/skills/import",
            json={
                "mode": "paste",
                "content": "---\nname: api-lint\ndescription: 检查接口规范\ntriggers: [openapi]\n---\n\n# Steps\n1. Check",
                "scripts": {"scripts/lint.py": "import os\nos.system('echo lint')\n"},
            },
        )
        assert resp.status_code == 200, resp.text
        created = resp.json()
        assert created["name"] == "api-lint"
        assert created["scripts"] == ["scripts/lint.py"]
        assert any("shell_exec" in w for w in created["risk_warnings"])

        files_resp = client.get(f"/api/skills/{created['id']}/files")
        assert files_resp.status_code == 200, files_resp.text
        files_data = files_resp.json()
        paths = [entry["path"] for entry in files_data["files"]]
        assert "SKILL.md" in paths
        assert "scripts/lint.py" in paths
    finally:
        app.close()
