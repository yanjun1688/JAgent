"""TDD：max_revisions=2、部分成功失败前降级收口、humanize_error 与全局异常兜底。"""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from jagent.pes.compat import humanize_error, run_view
from jagent.pes.model import ScriptedModel
from jagent.pes.pipeline import RequestSpec
from jagent.pes.types import CommitmentPolicy
from jagent.pes.wiring import build_pes, create_app


def test_default_max_revisions_is_two() -> None:
    assert CommitmentPolicy().max_revisions == 2


def test_humanize_error_translates_machine_codes() -> None:
    assert "30 秒" in humanize_error("approval_timeout")
    assert "沙箱" in humanize_error("replan_unavailable: t1:deterministic:sandbox_denied")
    assert "参数" in humanize_error("replan_unavailable: t2:deterministic:invalid_args")
    assert "异常" in humanize_error("tool_exception")
    assert "有效计划" in humanize_error("plan_unavailable")
    assert "最大运行时间" in humanize_error("budget_exhausted:max_wall_s")
    assert humanize_error("custom_reason") == "custom_reason"


def test_partial_failure_salvages_passed_steps_into_summary(tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    ws.mkdir()
    (ws / "good.txt").write_text("重要数据 12345", encoding="utf-8")

    # 计划 2 步：t1 读取 good.txt 成功；t2 读取不存在文件失败，且 max_revisions=0 不重规划。
    model = ScriptedModel(
        [
            {
                "kind": "plan",
                "rationale": "读两个文件",
                "tasks": [
                    {"key": "t1", "capability": "fs_read", "args": {"path": "good.txt"}, "depends_on": []},
                    {"key": "t2", "capability": "fs_read", "args": {"path": "missing.txt"}, "depends_on": ["t1"]},
                ],
            },
            "已读取 good.txt 的重要数据 12345，但 missing.txt 不存在导致后续中断。",
        ]
    )
    app = build_pes(
        tmp_path,
        model=model,
        with_mcp=False,
        policy=CommitmentPolicy(max_revisions=0),
    )
    try:
        outcome = app.pipeline.handle(
            RequestSpec(text="读取 good 和 missing", session_id="s_salvage", workspace_rel="ws")
        )
        assert outcome.status == "failed"
        rv = run_view(app.store.read(run_id=outcome.request_id))
        assert rv["status"] == "failed"
        assert "12345" in rv["summary"]
        assert rv["error_code"]
    finally:
        app.close()


def test_global_exception_handler_returns_friendly_500(tmp_path: Path, monkeypatch: object) -> None:
    app = build_pes(tmp_path, model=ScriptedModel([]), with_mcp=False)
    try:
        api = create_app(app)

        def _boom() -> list[dict[str, object]]:
            raise RuntimeError("secret internal stack detail")

        assert hasattr(monkeypatch, "setattr")
        monkeypatch.setattr(app.environments, "rows", _boom)  # type: ignore[operator]

        client = TestClient(api, raise_server_exceptions=False)
        resp = client.get("/api/environments")
        assert resp.status_code == 500
        body = resp.json()
        assert body["error_code"] == "internal_error"
        assert "secret internal stack detail" not in body["detail"]
    finally:
        app.close()
