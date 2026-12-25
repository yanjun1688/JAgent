"""_replan 有界重试与 plan.rejected 诊断落盘回归测试。"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from jagent.pes.contracts import EventType
from jagent.pes.pipeline import RequestSpec
from jagent.pes.ports import ModelReply
from jagent.pes.wiring import build_pes


class _ReplanRecordingModel:
    """按顺序返回预置字符串（可含非法 JSON），并记录收到的每次 prompt。"""

    def __init__(self, replies: list[str | dict[str, Any]]) -> None:
        self._replies = [r if isinstance(r, str) else json.dumps(r, ensure_ascii=False) for r in replies]
        self.prompts: list[str] = []

    def complete(
        self,
        *,
        system: str,
        prompt: str,
        temperature: float = 0.0,
        thinking: str = "inherit",
    ) -> ModelReply:
        self.prompts.append(prompt)
        text = self._replies.pop(0) if self._replies else "{}"
        return ModelReply(text=text, tokens_in=10, tokens_out=10)


def test_replan_retries_unparseable_json_and_recovers(tmp_path: Path) -> None:
    ws = tmp_path / "ws" / "req_replan_ok"
    ws.mkdir(parents=True, exist_ok=True)
    (ws / "ok.txt").write_text("recovered", encoding="utf-8")

    plan_missing = {
        "kind": "plan",
        "rationale": "读不存在的文件触发 replan",
        "tasks": [{"key": "t1", "capability": "fs_read", "args": {"path": "missing.txt"}, "depends_on": []}],
    }
    bad_json_reply = '{"kind":"plan","tasks":[{"key":"t1","args":{"script":"bad\nunescaped"'
    plan_ok = {
        "kind": "plan",
        "rationale": "改读存在的 ok.txt",
        "tasks": [{"key": "t1", "capability": "fs_read", "args": {"path": "ok.txt"}, "depends_on": []}],
    }
    summary_ok = {
        "conclusion": "已读取 ok.txt。",
        "reasons": [{"text": "fs.read 返回 recovered", "kind": "sourced", "ref": "step:t1"}],
    }
    model = _ReplanRecordingModel([plan_missing, bad_json_reply, plan_ok, summary_ok])
    app = build_pes(tmp_path, model=model, with_mcp=False)
    try:
        outcome = app.pipeline.handle(RequestSpec(text="读取文件", session_id="s1", request_id="req_replan_ok"))
        assert outcome.status == "completed"
        events = app.store.read(run_id="req_replan_ok")
        rejected = [e for e in events if e.type is EventType.PLAN_REJECTED]
        assert len(rejected) == 1
        assert rejected[0].payload["plan_version"] == 2
        assert rejected[0].payload["issues"][0]["code"] == "unparseable_reply"
        assert any(e.type is EventType.PLAN_REVISED for e in events)
        # 第 2 次 replan prompt（索引 2）应带上上一轮被拒原因
        assert "unparseable_reply" in model.prompts[2]
    finally:
        app.close()


def test_replan_exhausted_emits_diagnostic_rejected_and_reason(tmp_path: Path) -> None:
    plan_missing = {
        "kind": "plan",
        "rationale": "读不存在的文件触发 replan",
        "tasks": [{"key": "t1", "capability": "fs_read", "args": {"path": "missing.txt"}, "depends_on": []}],
    }
    bad_draft = {
        "kind": "plan",
        "rationale": "引用未知能力",
        "tasks": [{"key": "t1", "capability": "no_such_cap", "args": {}, "depends_on": []}],
    }
    model = _ReplanRecordingModel([plan_missing, bad_draft, bad_draft, bad_draft])
    app = build_pes(tmp_path, model=model, with_mcp=False)
    try:
        outcome = app.pipeline.handle(RequestSpec(text="读取文件", session_id="s2", request_id="req_replan_fail"))
        assert outcome.status == "failed"
        events = app.store.read(run_id="req_replan_fail")
        rejected = [e for e in events if e.type is EventType.PLAN_REJECTED]
        assert len(rejected) == 3
        assert all(e.payload["plan_version"] == 2 and e.payload["issues"] for e in rejected)
        failed = [e for e in events if e.type is EventType.RUN_FAILED]
        assert failed and failed[-1].payload["reason"] == "replan_rejected:draft"
    finally:
        app.close()
