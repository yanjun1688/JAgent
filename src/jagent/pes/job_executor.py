"""有界后台 Job 调度器：同步校验落盘、有界背压拒绝、异常收敛与优雅停机。"""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
from concurrent.futures import wait as wait_futures

from .job_runner import JobRunner, JobSpec
from .jobs import JobView

logger = logging.getLogger(__name__)


class JobQueueFullError(RuntimeError):
    """后台调度队列已满（触发背压拒绝）。"""


class JobExecutor:
    """单进程有界线程池调度器，驱动 JobRunner 后台执行。"""

    def __init__(self, runner: JobRunner, *, max_workers: int = 2, max_queued: int = 8) -> None:
        if max_workers < 1:
            raise ValueError("max_workers must be >= 1")
        if max_queued < 0:
            raise ValueError("max_queued must be >= 0")
        self._runner = runner
        self._max_workers = max_workers
        self._capacity = max_workers + max_queued
        self._pool = ThreadPoolExecutor(max_workers=max_workers, thread_name_prefix="jagent-job")
        self._lock = threading.Lock()
        self._pending: dict[str, Future[None]] = {}
        self._done_events: dict[str, threading.Event] = {}
        self._shutting_down = False

    def submit_async(self, spec: JobSpec) -> JobView:
        with self._lock:
            self._ensure_accepting()
        view = self._runner.create(spec)
        try:
            self._enqueue(view.job_id, lambda: self._runner.run(view.job_id))
        except Exception as exc:
            self._runner.fail_unexpected(view.job_id, f"enqueue_failed:{type(exc).__name__}")
            raise
        return view

    def decide_async(
        self,
        job_id: str,
        *,
        decision: str,
        approval_id: str = "",
        delta: str = "",
    ) -> JobView:
        with self._lock:
            self._ensure_accepting(job_id=job_id)
        epoch_run_id, token = self._runner.prepare_decide(job_id, approval_id=approval_id)

        def _resume() -> None:
            self._runner.pipeline.decide(epoch_run_id, approval_id=token, decision=decision, delta=delta)
            self._runner.run(job_id)

        self._enqueue(job_id, _resume)
        return self._runner.view(job_id)

    def answer_async(self, job_id: str, *, text: str) -> JobView:
        with self._lock:
            self._ensure_accepting(job_id=job_id)
        epoch_run_id = self._runner.prepare_answer(job_id)

        def _resume() -> None:
            self._runner.pipeline.answer(epoch_run_id, text=text)
            self._runner.run(job_id)

        self._enqueue(job_id, _resume)
        return self._runner.view(job_id)

    def resume_async(self, job_id: str) -> bool:
        """若指定 Job 存在、未终态且未在后台运行，则将其重新入队推进。"""
        try:
            view = self._runner.view(job_id)
        except KeyError:
            return False
        if view.terminal:
            return False
        try:
            self._enqueue(job_id, lambda: self._runner.run(job_id))
        except (ValueError, RuntimeError, JobQueueFullError):
            return False
        return True

    def wait(self, job_id: str, timeout: float = 10.0) -> JobView:
        with self._lock:
            done_ev = self._done_events.get(job_id)
        if done_ev is not None and not done_ev.wait(timeout=timeout):
            raise TimeoutError(f"timed out waiting for job {job_id}")
        return self._runner.view(job_id)

    def active_job_ids(self) -> tuple[str, ...]:
        with self._lock:
            return tuple(sorted(self._pending))

    def shutdown(self, *, cancel_active: bool = True, timeout: float = 5.0) -> None:
        with self._lock:
            self._shutting_down = True
            active_ids = list(self._pending)
            futures = list(self._pending.values())
        if cancel_active:
            for jid in active_ids:
                try:
                    self._runner.cancel(jid, "server shutting down")
                except Exception:  # noqa: BLE001 - 停机阶段尽力取消全部活跃任务
                    logger.exception("failed to cancel active job %s during shutdown", jid)
        if futures:
            wait_futures(futures, timeout=max(0.0, float(timeout)))
        self._pool.shutdown(wait=False, cancel_futures=True)

    # ------------------------------------------------------------------ 内部 --
    def _ensure_accepting(self, *, job_id: str | None = None) -> None:
        if self._shutting_down:
            raise RuntimeError("job executor is shutting down")
        if job_id is not None and job_id in self._pending:
            raise ValueError(f"job is already active in background: {job_id}")
        if len(self._pending) >= self._capacity:
            raise JobQueueFullError(f"job queue is full (capacity={self._capacity})")

    def _enqueue(self, job_id: str, work: Callable[[], object]) -> None:
        done_ev = threading.Event()
        with self._lock:
            self._ensure_accepting(job_id=job_id)
            self._done_events[job_id] = done_ev
            future = self._pool.submit(self._guarded_run, job_id, work, done_ev)
            self._pending[job_id] = future

    def _guarded_run(self, job_id: str, work: Callable[[], object], done_ev: threading.Event) -> None:
        try:
            work()
        except Exception as exc:  # noqa: BLE001 - 防止后台 Future 静默吞错导致僵尸 running
            logger.exception("unhandled exception in background job %s", job_id)
            try:
                self._runner.fail_unexpected(job_id, f"worker_exception:{type(exc).__name__}")
            except Exception:  # noqa: BLE001
                logger.exception("failed to persist failure state for job %s", job_id)
        finally:
            with self._lock:
                self._pending.pop(job_id, None)
            done_ev.set()
