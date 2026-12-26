"""E5 收尾 Wave 1 TDD：EventStore 唤醒原语 + 有界 JobExecutor（背压、时序、异常、停机）。"""

from __future__ import annotations

import json
import threading
from pathlib import Path
from typing import Any

import pytest

from jagent.pes.contracts import EventDraft, EventType
from jagent.pes.harness.store import EventStore
from jagent.pes.job_executor import JobExecutor, JobQueueFullError
from jagent.pes.job_runner import JobSpec
from jagent.pes.model import ModelReply, ScriptedModel
from jagent.pes.wiring import build_pes

PLAN_WRITE = {
    "kind": "plan",
    "rationale": "写入文件",
    "tasks": [
        {
            "key": "t1",
            "capability": "fs_write",
            "args": {"path": "out.txt", "content": "OK"},
            "depends_on": [],
        }
    ],
}
PLAN_DELETE = {
    "kind": "plan",
    "rationale": "写入后删除（需人工审批）",
    "tasks": [
        {"key": "t1", "capability": "fs_write", "args": {"path": "x.txt", "content": "1"}, "depends_on": []},
        {"key": "t2", "capability": "fs_delete", "args": {"path": "x.txt"}, "depends_on": ["t1"]},
    ],
}
SUMMARY_OK = {
    "conclusion": "任务已完成。",
    "reasons": [{"text": "fs.write 成功", "kind": "sourced", "ref": "step:t1"}],
}
SUMMARY_DELETE = {
    "conclusion": "已删除 x.txt。",
    "reasons": [
        {"text": "fs.write 成功", "kind": "sourced", "ref": "step:t1"},
        {"text": "fs.delete 成功", "kind": "sourced", "ref": "step:t2"},
    ],
}
DECIDE_DONE = {
    "decision": "done",
    "reason": "目标已完成",
    "evidence_refs": ["step:t1"],
    "next_focus": "",
}


class _GatedModel:
    """在第一次调用时通过 threading.Event 精确卡住后台线程，消除测试 sleep。"""

    def __init__(self) -> None:
        self.entered = threading.Event()
        self.release = threading.Event()
        self._lock = threading.Lock()
        self._calls = 0
        self._replies = [PLAN_WRITE, SUMMARY_OK, DECIDE_DONE]

    def complete(self, *, system: str, prompt: str, **kwargs: Any) -> ModelReply:
        with self._lock:
            idx = self._calls
            self._calls += 1
        if idx == 0:
            self.entered.set()
            self.release.wait(timeout=10.0)
        payload = self._replies[idx % len(self._replies)]
        return ModelReply(text=json.dumps(payload, ensure_ascii=False))


def test_event_store_wait_for_new_wakes_on_append_and_close_waiters(tmp_path: Path) -> None:
    store = EventStore(tmp_path / "events.db")
    try:
        woken: dict[str, int] = {}

        def _waiter() -> None:
            woken["seq"] = store.wait_for_new(0, timeout=5.0)

        t = threading.Thread(target=_waiter, daemon=True)
        t.start()
        store.append(
            [
                EventDraft(
                    type=EventType.JOB_STARTED, payload={"job_id": "j1", "goal": "g", "max_epochs": 1}, session_id="s1"
                )
            ]
        )
        t.join(timeout=3.0)
        assert not t.is_alive()
        assert woken["seq"] >= 1

        closed_woken: dict[str, int] = {}

        def _waiter_close() -> None:
            closed_woken["seq"] = store.wait_for_new(woken["seq"], timeout=5.0)

        t2 = threading.Thread(target=_waiter_close, daemon=True)
        t2.start()
        store.close_waiters()
        t2.join(timeout=3.0)
        assert not t2.is_alive()
        assert closed_woken["seq"] == woken["seq"]
    finally:
        store.close()


def test_job_executor_submit_async_persists_before_returning_and_completes(tmp_path: Path) -> None:
    model = _GatedModel()
    app = build_pes(tmp_path, model=model, with_mcp=False)
    executor = JobExecutor(app.jobs, max_workers=2, max_queued=4)
    try:
        view = executor.submit_async(JobSpec(goal="写文件并完成"))
        assert view.job_id.startswith("job_")
        assert app.jobs.view(view.job_id).job_id == view.job_id

        assert model.entered.wait(timeout=5.0)
        model.release.set()

        final = executor.wait(view.job_id, timeout=10.0)
        assert final.status == "completed"
        assert final.terminal is True
    finally:
        executor.shutdown(cancel_active=True, timeout=5.0)
        app.close()


def test_job_executor_backpressure_rejects_with_queue_full_error(tmp_path: Path) -> None:
    model = _GatedModel()
    app = build_pes(tmp_path, model=model, with_mcp=False)
    executor = JobExecutor(app.jobs, max_workers=1, max_queued=1)
    try:
        j1 = executor.submit_async(JobSpec(goal="任务一", job_id="job_bp_1"))
        assert model.entered.wait(timeout=5.0)
        j2 = executor.submit_async(JobSpec(goal="任务二", job_id="job_bp_2"))
        assert len(executor.active_job_ids()) == 2

        with pytest.raises(JobQueueFullError):
            executor.submit_async(JobSpec(goal="任务三", job_id="job_bp_3"))

        assert app.store.read(job_id="job_bp_3") == []

        model.release.set()
        assert executor.wait(j1.job_id, timeout=10.0).status == "completed"
        assert executor.wait(j2.job_id, timeout=10.0).status == "completed"
    finally:
        executor.shutdown(cancel_active=True, timeout=5.0)
        app.close()


def test_job_executor_decide_async_validates_synchronously_and_resumes_in_background(tmp_path: Path) -> None:
    app = build_pes(
        tmp_path,
        model=ScriptedModel([PLAN_DELETE, SUMMARY_DELETE, DECIDE_DONE]),
        with_mcp=False,
    )
    executor = JobExecutor(app.jobs, max_workers=2, max_queued=4)
    try:
        first = executor.submit_async(JobSpec(goal="写文件后删除"))
        paused = executor.wait(first.job_id, timeout=10.0)
        assert paused.status == "waiting_human"

        with pytest.raises(ValueError):
            executor.answer_async(first.job_id, text="不是澄清")

        resumed = executor.decide_async(first.job_id, decision="approve")
        assert resumed.job_id == first.job_id
        final = executor.wait(first.job_id, timeout=10.0)
        assert final.status == "completed"
    finally:
        executor.shutdown(cancel_active=True, timeout=5.0)
        app.close()


def test_job_executor_guarded_run_never_swallows_unexpected_exception(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app = build_pes(tmp_path, model=ScriptedModel([PLAN_WRITE, SUMMARY_OK, DECIDE_DONE]), with_mcp=False)
    executor = JobExecutor(app.jobs, max_workers=1, max_queued=2)
    try:

        def _boom(_job_id: str) -> Any:
            raise RuntimeError("boom")

        monkeypatch.setattr(app.jobs, "run", _boom)
        view = executor.submit_async(JobSpec(goal="触发意外异常"))
        final = executor.wait(view.job_id, timeout=10.0)
        assert final.terminal is True
        assert final.status == "failed"
        assert "worker_exception:RuntimeError" in final.reason
    finally:
        executor.shutdown(cancel_active=True, timeout=5.0)
        app.close()


def test_job_executor_shutdown_cancels_active_jobs_and_drains_cleanly(tmp_path: Path) -> None:
    model = _GatedModel()
    app = build_pes(tmp_path, model=model, with_mcp=False)
    executor = JobExecutor(app.jobs, max_workers=1, max_queued=2)
    try:
        view = executor.submit_async(JobSpec(goal="停机测试"))
        assert model.entered.wait(timeout=5.0)
        model.release.set()
        executor.shutdown(cancel_active=True, timeout=5.0)
        final = app.jobs.view(view.job_id)
        assert final.terminal is True
        assert executor.active_job_ids() == ()
    finally:
        app.close()
