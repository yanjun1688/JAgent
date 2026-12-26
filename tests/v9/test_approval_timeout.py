"""TDD：审批 30 秒超时自动取消、历史僵尸单清理与 expires_at 视图透出。"""

from __future__ import annotations

import time
from pathlib import Path

from jagent.pes.compat import run_view
from jagent.pes.contracts import EventDraft, EventType
from jagent.pes.execute import APPROVAL_TTL_S
from jagent.pes.model import ScriptedModel
from jagent.pes.wiring import build_pes


def test_approval_ttl_is_30s_and_expires_stale_runs(tmp_path: Path) -> None:
    assert APPROVAL_TTL_S == 30.0
    app = build_pes(tmp_path, model=ScriptedModel([]), with_mcp=False)
    try:
        sid = "s_timeout"
        rid = "req_timeout"
        app.store.append(
            [
                EventDraft(
                    type=EventType.RUN_STARTED,
                    payload={"run_id": rid, "kind": "pes", "env": {}},
                    session_id=sid,
                ),
                EventDraft(
                    type=EventType.CONTEXT_CREATED,
                    payload={
                        "run_id": rid,
                        "request_id": rid,
                        "session_id": sid,
                        "text": "写文件",
                        "stage_versions": {"planning": "llm"},
                    },
                    session_id=sid,
                ),
                EventDraft(
                    type=EventType.STAGE_STARTED,
                    payload={"run_id": rid, "stage": "executing", "stage_version": "llm"},
                    session_id=sid,
                ),
                EventDraft(
                    type=EventType.APPROVAL_REQUESTED,
                    payload={
                        "run_id": rid,
                        "step_id": "t1",
                        "token": "tok_1",
                        "payload_hash": "h1",
                        "expires_at": time.time() - 5.0,
                        "tool": "fs.write",
                    },
                    session_id=sid,
                    step_id="t1",
                ),
                EventDraft(
                    type=EventType.RUN_SUSPENDED,
                    payload={"run_id": rid, "at_step": "t1"},
                    session_id=sid,
                    step_id="t1",
                ),
            ]
        )
        rv_before = run_view(app.store.read(run_id=rid))
        assert rv_before["status"] == "waiting_human"
        assert rv_before["approval"] is not None
        assert rv_before["approval"]["expires_at"] > 0

        assert app.pipeline.expire_stale_approval(rid) is True
        rv_after = run_view(app.store.read(run_id=rid))
        assert rv_after["status"] == "cancelled"
        assert rv_after["approval"] is None
    finally:
        app.close()


def test_expire_all_stale_approvals_cleans_zombie_runs(tmp_path: Path) -> None:
    app = build_pes(tmp_path, model=ScriptedModel([]), with_mcp=False)
    try:
        for rid, exp in [("req_old", time.time() - 10.0), ("req_fresh", time.time() + 25.0)]:
            app.store.append(
                [
                    EventDraft(
                        type=EventType.RUN_STARTED,
                        payload={"run_id": rid, "kind": "pes", "env": {}},
                        session_id="s1",
                    ),
                    EventDraft(
                        type=EventType.APPROVAL_REQUESTED,
                        payload={
                            "run_id": rid,
                            "step_id": "t1",
                            "token": f"tok_{rid}",
                            "payload_hash": "h",
                            "expires_at": exp,
                            "tool": "subagent.code_runner",
                        },
                        session_id="s1",
                        step_id="t1",
                    ),
                    EventDraft(
                        type=EventType.RUN_SUSPENDED,
                        payload={"run_id": rid, "at_step": "t1"},
                        session_id="s1",
                        step_id="t1",
                    ),
                ]
            )

        cleaned = app.pipeline.expire_all_stale_approvals()
        assert cleaned == 1
        assert run_view(app.store.read(run_id="req_old"))["status"] == "cancelled"
        assert run_view(app.store.read(run_id="req_fresh"))["status"] == "waiting_human"
    finally:
        app.close()
