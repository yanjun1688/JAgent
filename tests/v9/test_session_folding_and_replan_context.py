"""TDD：adopted job 会话归并（防双份渲染）与重规划承接已完成步骤观测上下文。"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from jagent.pes.compat import messages_page, sessions_page
from jagent.pes.contracts import EventType
from jagent.pes.harness.writer import Writer
from jagent.pes.model import ModelReply, ScriptedModel
from jagent.pes.pipeline import RequestSpec
from jagent.pes.planning import replan_hint_block
from jagent.pes.ports import ModelPort
from jagent.pes.types import CommitmentPolicy
from jagent.pes.wiring import build_pes, create_app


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


def _emit_run(
    store: Any,
    *,
    session_id: str,
    run_id: str,
    goal: str,
    conclusion: str,
) -> None:
    w = Writer(store, session_id)
    w.emit(EventType.RUN_STARTED, {"run_id": run_id, "kind": "chat", "env": "test"})
    w.emit(
        EventType.CONTEXT_CREATED,
        {"run_id": run_id, "request_id": run_id, "stage_versions": {}, "text": goal},
    )
    w.emit(
        EventType.SUMMARY_RENDERED,
        {
            "run_id": run_id,
            "generated_by": "test",
            "sourced_count": 0,
            "inferred_count": 0,
            "conclusion": conclusion,
        },
    )
    w.emit(EventType.RUN_COMPLETED, {"run_id": run_id, "result": {"status": "completed"}})


def test_adopted_job_folds_into_parent_session_and_dedups_user_bubble(tmp_path: Path) -> None:
    app = build_pes(tmp_path, model=ScriptedModel([]), with_mcp=False)
    try:
        _emit_run(
            app.store,
            session_id="s_parent01",
            run_id="req_epoch1",
            goal="帮我规划 12.28 成都出发去哪玩",
            conclusion="第 1 阶段结论：建议去西昌。",
        )
        # Job 带有 parent_session_id，且 Epoch 2 记在 job:job_abc 下
        w_job = Writer(app.store, "job:job_abc")
        w_job.emit(
            EventType.JOB_STARTED,
            {
                "job_id": "job_abc",
                "goal": "帮我规划 12.28 成都出发去哪玩",
                "max_epochs": 4,
                "parent_session_id": "s_parent01",
            },
        )
        _emit_run(
            app.store,
            session_id="job:job_abc",
            run_id="req_epoch2",
            goal="帮我规划 12.28 成都出发去哪玩",
            conclusion="第 2 阶段结论：已查明车次与酒店。",
        )
        # 独立 Job（无 parent_session_id）应保留独立会话条目
        w_solo = Writer(app.store, "job:job_solo")
        w_solo.emit(
            EventType.JOB_STARTED,
            {"job_id": "job_solo", "goal": "独立多轮任务", "max_epochs": 4},
        )
        _emit_run(
            app.store,
            session_id="job:job_solo",
            run_id="req_solo1",
            goal="独立多轮任务",
            conclusion="独立任务完成。",
        )

        client = TestClient(create_app(app))
        sess_resp = client.get("/api/sessions")
        assert sess_resp.status_code == 200
        sess_ids = [item["session_id"] for item in sess_resp.json()["sessions"]]
        assert "s_parent01" in sess_ids
        assert "job:job_abc" not in sess_ids
        assert "job:job_solo" in sess_ids

        parent_row = next(item for item in sess_resp.json()["sessions"] if item["session_id"] == "s_parent01")
        assert parent_row["runs"] == 2
        assert parent_row["last_run_id"] == "req_epoch2"

        msg_resp = client.get("/api/sessions/s_parent01/messages")
        assert msg_resp.status_code == 200
        msgs = msg_resp.json()["messages"]
        user_msgs = [m for m in msgs if m["role"] == "user"]
        agent_msgs = [m for m in msgs if m["role"] == "agent"]
        assert len(user_msgs) == 1
        assert [m["text"] for m in agent_msgs] == [
            "第 1 阶段结论：建议去西昌。",
            "第 2 阶段结论：已查明车次与酒店。",
        ]
    finally:
        app.close()


def test_compat_sessions_and_messages_fold_directly(tmp_path: Path) -> None:
    app = build_pes(tmp_path, model=ScriptedModel([]), with_mcp=False)
    try:
        _emit_run(app.store, session_id="s_p", run_id="r1", goal="目标A", conclusion="答复1")
        _emit_run(app.store, session_id="job:j1", run_id="r2", goal="目标A", conclusion="答复2")
        grouped = {"r1": app.store.read(run_id="r1"), "r2": app.store.read(run_id="r2")}
        parents = {"job:j1": "s_p"}

        sp = sessions_page(grouped, job_parents=parents)
        assert [row["session_id"] for row in sp["sessions"]] == ["s_p"]
        mp = messages_page(grouped, "s_p", job_parents=parents)
        assert [m["role"] for m in mp["messages"]] == ["user", "agent", "agent"]
    finally:
        app.close()


def test_replan_hint_block_renders_completed_steps() -> None:
    block = replan_hint_block(
        {
            "step_id": "t2",
            "failure_class": "deterministic",
            "error_code": "file_not_found",
            "error_message": "missing.txt not found",
            "plan_lines": ["t1 fs_read", "t2 fs_read"],
            "completed_steps": [
                {"step_id": "t1", "tool": "fs.read", "output": '{"city":"西昌","temp":"18C"}'},
            ],
        }
    )
    assert "已完成步骤及真实输出" in block
    assert "t1 (fs.read)" in block
    assert "西昌" in block
    assert "18C" in block
    assert "输出完整 tasks 列表" in block


def test_pipeline_replan_receives_completed_observations_and_skips_t1(tmp_path: Path, monkeypatch: object) -> None:
    assert hasattr(monkeypatch, "setenv")
    monkeypatch.setenv("JAGENT_STRUCTURED_PLANNING", "0")  # type: ignore[operator]
    ws = tmp_path / "ws"
    ws.mkdir()
    (ws / "city_info.txt").write_text("目的地：西昌，气温 18C", encoding="utf-8")
    (ws / "backup.txt").write_text("西昌直达动车方案：C42 08:10", encoding="utf-8")

    model = _RecordingModel(
        [
            # 初版计划：t1 成功读 city_info.txt，t2 读不存在的 missing.txt 触发 replan
            json.dumps(
                {
                    "kind": "plan",
                    "rationale": "先读城市再读方案",
                    "tasks": [
                        {"key": "t1", "capability": "fs_read", "args": {"path": "city_info.txt"}, "depends_on": []},
                        {"key": "t2", "capability": "fs_read", "args": {"path": "missing.txt"}, "depends_on": ["t1"]},
                    ],
                },
                ensure_ascii=False,
            ),
            # 第二版计划：保留 t1，修正 t2 改读 backup.txt
            json.dumps(
                {
                    "kind": "plan",
                    "rationale": "保留已通过的 t1，修正 t2 路径",
                    "tasks": [
                        {"key": "t1", "capability": "fs_read", "args": {"path": "city_info.txt"}, "depends_on": []},
                        {"key": "t2", "capability": "fs_read", "args": {"path": "backup.txt"}, "depends_on": ["t1"]},
                    ],
                },
                ensure_ascii=False,
            ),
            "已结合西昌 18C 与直达动车 C42 完成规划。",
        ]
    )

    app = build_pes(
        tmp_path,
        model=model,
        with_mcp=False,
        policy=CommitmentPolicy(max_revisions=2),
    )
    try:
        outcome = app.pipeline.handle(
            RequestSpec(text="查询西昌天气和交通方案", session_id="s_replan_ctx", workspace_rel="ws")
        )
        assert outcome.status == "completed"
        # 第二次模型调用是 _replan：它的 prompt 必须包含 t1 的真实输出
        assert len(model.prompts) >= 2
        replan_prompt = model.prompts[1]
        assert "已完成步骤及真实输出" in replan_prompt
        assert "西昌" in replan_prompt
        assert "18C" in replan_prompt

        # 验证 t1 只被执行了 1 次（replan 后直接跳过）
        events = app.store.read(run_id=outcome.request_id)
        t1_starts = [ev for ev in events if ev.type is EventType.STEP_STARTED and ev.step_id == "t1"]
        assert len(t1_starts) == 1
    finally:
        app.close()
