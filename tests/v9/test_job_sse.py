"""E5 收尾 Wave 2 TDD：HTTP 异步提交/审批/背压 429 + 异步 SSE 流与断点续传。"""

from __future__ import annotations

import json
import threading
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from jagent.pes.job_executor import JobExecutor
from jagent.pes.wiring import build_pes, create_app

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
    "rationale": "先写后删（需审批）",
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
    def __init__(self, replies: list[dict[str, Any]] | None = None) -> None:
        self.entered = threading.Event()
        self.release = threading.Event()
        self._lock = threading.Lock()
        self._calls = 0
        self._replies = replies or [PLAN_WRITE, SUMMARY_OK, DECIDE_DONE]

    def complete(self, *, system: str, prompt: str, **kwargs: Any) -> Any:
        from jagent.pes.model import ModelReply

        with self._lock:
            idx = self._calls
            self._calls += 1
        if idx == 0:
            self.entered.set()
            self.release.wait(timeout=10.0)
        payload = self._replies[idx % len(self._replies)]
        return ModelReply(text=json.dumps(payload, ensure_ascii=False))


def _parse_sse_frames(raw_text: str) -> list[dict[str, str]]:
    frames: list[dict[str, str]] = []
    for block in raw_text.split("\n\n"):
        lines = [line for line in block.splitlines() if line and not line.startswith(":")]
        if not lines:
            continue
        frame: dict[str, str] = {}
        for line in lines:
            if ":" in line:
                k, v = line.split(":", 1)
                frame[k.strip()] = v.lstrip()
        if frame:
            frames.append(frame)
    return frames


def test_http_post_jobs_background_returns_202_and_completes(tmp_path: Path) -> None:
    model = _GatedModel()
    app = build_pes(tmp_path, model=model, with_mcp=False)
    try:
        client = TestClient(create_app(app))
        resp = client.post("/jobs", json={"goal": "写文件", "background": True})
        assert resp.status_code == 202, resp.text
        job_id = resp.json()["job_id"]

        assert model.entered.wait(timeout=5.0)
        model.release.set()

        assert app.job_executor is not None
        final = app.job_executor.wait(job_id, timeout=10.0)
        assert final.status == "completed"
    finally:
        app.close()


def test_http_jobs_background_backpressure_returns_429(tmp_path: Path) -> None:
    model = _GatedModel()
    app = build_pes(tmp_path, model=model, with_mcp=False)
    assert app.jobs is not None
    if app.job_executor is not None:
        app.job_executor.shutdown(cancel_active=False, timeout=1.0)
    app.job_executor = JobExecutor(app.jobs, max_workers=1, max_queued=0)
    try:
        client = TestClient(create_app(app))
        r1 = client.post("/jobs", json={"goal": "任务一", "background": True})
        assert r1.status_code == 202, r1.text
        assert model.entered.wait(timeout=5.0)

        r2 = client.post("/jobs", json={"goal": "任务二", "background": True})
        assert r2.status_code == 429, r2.text

        model.release.set()
        app.job_executor.wait(r1.json()["job_id"], timeout=10.0)
    finally:
        app.close()


def test_http_jobs_background_decide_returns_202(tmp_path: Path) -> None:
    from jagent.pes.model import ScriptedModel

    app = build_pes(tmp_path, model=ScriptedModel([PLAN_DELETE, SUMMARY_DELETE, DECIDE_DONE]), with_mcp=False)
    try:
        client = TestClient(create_app(app))
        r1 = client.post("/jobs", json={"goal": "写后删", "background": True})
        assert r1.status_code == 202
        job_id = r1.json()["job_id"]

        assert app.job_executor is not None
        paused = app.job_executor.wait(job_id, timeout=10.0)
        assert paused.status == "waiting_human"

        r2 = client.post(f"/jobs/{job_id}/decision", json={"decision": "approve", "background": True})
        assert r2.status_code == 202, r2.text
        final = app.job_executor.wait(job_id, timeout=10.0)
        assert final.status == "completed"
    finally:
        app.close()


def test_http_jobs_stream_sse_emits_job_and_run_events_and_closes_on_terminal(tmp_path: Path) -> None:
    model = _GatedModel()
    app = build_pes(tmp_path, model=model, with_mcp=False)
    try:
        client = TestClient(create_app(app))
        r1 = client.post("/jobs", json={"goal": "SSE 实时流测试", "background": True})
        assert r1.status_code == 202
        job_id = r1.json()["job_id"]

        assert model.entered.wait(timeout=5.0)
        model.release.set()

        with client.stream("GET", f"/jobs/{job_id}/stream") as stream_resp:
            assert stream_resp.status_code == 200
            assert stream_resp.headers["content-type"].startswith("text/event-stream")
            body = "".join(stream_resp.iter_text())

        frames = _parse_sse_frames(body)
        event_names = [f.get("event") for f in frames]
        assert "job.started" in event_names, event_names
        assert "job.epoch_started" in event_names, event_names
        assert "run.started" in event_names, event_names
        assert event_names[-1] == "job.finished", event_names
        seqs = [int(f["id"]) for f in frames]
        assert seqs == sorted(seqs) and len(seqs) == len(set(seqs))
    finally:
        app.close()


def test_http_jobs_stream_supports_last_event_id_resume_and_404_unknown(tmp_path: Path) -> None:
    from jagent.pes.model import ScriptedModel

    app = build_pes(tmp_path, model=ScriptedModel([PLAN_WRITE, SUMMARY_OK, DECIDE_DONE]), with_mcp=False)
    try:
        client = TestClient(create_app(app))
        assert client.get("/jobs/job_missing/stream").status_code == 404

        done = client.post("/jobs", json={"goal": "同步完成后断点拉流"})
        assert done.status_code == 200
        job_id = done.json()["job_id"]

        full = client.get(f"/jobs/{job_id}/stream?follow=false")
        assert full.status_code == 200
        frames = _parse_sse_frames(full.text)
        assert len(frames) >= 3
        mid_seq = frames[len(frames) // 2]["id"]

        resumed = client.get(
            f"/jobs/{job_id}/stream?follow=false",
            headers={"Last-Event-ID": mid_seq},
        )
        assert resumed.status_code == 200
        resumed_frames = _parse_sse_frames(resumed.text)
        assert resumed_frames
        assert all(int(f["id"]) > int(mid_seq) for f in resumed_frames)
    finally:
        app.close()


def test_http_get_jobs_lists_recent_jobs_newest_first(tmp_path: Path) -> None:
    from jagent.pes.model import ScriptedModel

    app = build_pes(
        tmp_path,
        model=ScriptedModel([PLAN_WRITE, SUMMARY_OK, DECIDE_DONE, PLAN_WRITE, SUMMARY_OK, DECIDE_DONE]),
        with_mcp=False,
    )
    try:
        client = TestClient(create_app(app))
        r1 = client.post("/jobs", json={"goal": "第一个任务"})
        r2 = client.post("/jobs", json={"goal": "第二个任务"})
        assert r1.status_code == 200 and r2.status_code == 200
        listed = client.get("/jobs?limit=10")
        assert listed.status_code == 200
        jobs = listed.json()["jobs"]
        assert [j["job_id"] for j in jobs[:2]] == [r2.json()["job_id"], r1.json()["job_id"]]
    finally:
        app.close()
