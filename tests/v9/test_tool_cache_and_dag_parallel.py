"""TDD：只读工具 TTL 缓存 + DAG 同层只读步骤并发执行。"""

from __future__ import annotations

import threading
import time
from pathlib import Path
from typing import Any

from jagent.pes.contracts import (
    Idempotency,
    SideEffect,
    Step,
    ToolResult,
    ToolSpec,
)
from jagent.pes.execute import Execution
from jagent.pes.harness.artifacts import ArtifactStore
from jagent.pes.harness.cache import ReadOnlyToolCache
from jagent.pes.harness.contract_snapshot import snapshot as snapshot_tools
from jagent.pes.harness.executor import Executor
from jagent.pes.harness.registry import ToolBundle, ToolRegistry
from jagent.pes.harness.store import EventStore
from jagent.pes.harness.verify import Verifier
from jagent.pes.harness.writer import Writer
from jagent.pes.projection import project
from jagent.pes.types import CommitmentPolicy, FrozenPlan, PlanDraft, TaskDraft


def _frozen(steps: tuple[Step, ...], *, goal: str = "test") -> FrozenPlan:
    tasks = tuple(TaskDraft(key=s.id, capability=s.tool, args=s.args, depends_on=s.depends_on) for s in steps)
    return FrozenPlan(
        draft=PlanDraft(tasks=tasks),
        steps=steps,
        capability_snapshot={},
        tool_snapshot=(),
        tool_snapshot_hash="h_test",
        version=1,
        digest="d" * 32,
        frozen_at=0.0,
    )


def test_readonly_tool_cache_hits_expires_evicts_and_isolates_copies() -> None:
    now = [100.0]
    cache = ReadOnlyToolCache(ttl_s=60.0, max_entries=2, clock=lambda: now[0])

    r1 = ToolResult(ok=True, data={"items": [1, 2]})
    cache.put("demo.quote", "1", {"symbol": "600519"}, r1)

    hit = cache.get("demo.quote", "1", {"symbol": "600519"})
    assert hit is not None and hit.data == {"items": [1, 2]}
    # 隔离性：修改返回值不得污染缓存条目
    hit.data["items"].append(999)
    hit2 = cache.get("demo.quote", "1", {"symbol": "600519"})
    assert hit2 is not None and hit2.data == {"items": [1, 2]}

    # 不同参数或版本不命中
    assert cache.get("demo.quote", "1", {"symbol": "300750"}) is None
    assert cache.get("demo.quote", "2", {"symbol": "600519"}) is None

    # 淘汰最旧条目
    cache.put("demo.quote", "1", {"symbol": "A"}, ToolResult(ok=True, data={"v": "A"}))
    cache.put("demo.quote", "1", {"symbol": "B"}, ToolResult(ok=True, data={"v": "B"}))
    assert cache.get("demo.quote", "1", {"symbol": "600519"}) is None
    assert cache.get("demo.quote", "1", {"symbol": "A"}) is not None

    # TTL 过期
    now[0] = 161.0
    assert cache.get("demo.quote", "1", {"symbol": "A"}) is None

    # ttl_s <= 0 关闭缓存；from_env 读取环境变量
    disabled = ReadOnlyToolCache.from_env({"JAGENT_TOOL_CACHE_TTL_S": "0"})
    assert disabled.ttl_s == 0.0
    disabled.put("demo.quote", "1", {"k": 1}, ToolResult(ok=True, data={"x": 1}))
    assert disabled.get("demo.quote", "1", {"k": 1}) is None
    assert ReadOnlyToolCache.from_env({}).ttl_s == 60.0


def test_executor_caches_external_readonly_only_not_fs_and_not_failures(tmp_path: Path) -> None:
    calls: dict[str, int] = {"quote": 0, "fail": 0, "fs.read": 0, "write": 0}
    fs_content = ["v1"]

    def quote_fn(args: dict[str, Any], _ws: Path, _t: float) -> ToolResult:
        calls["quote"] += 1
        return ToolResult(ok=True, data={"symbol": args["symbol"], "price": 100})

    def fail_fn(_args: dict[str, Any], _ws: Path, _t: float) -> ToolResult:
        calls["fail"] += 1
        return ToolResult(ok=False, error_code="timeout", error_message="transient")

    def fs_read_fn(_args: dict[str, Any], _ws: Path, _t: float) -> ToolResult:
        calls["fs.read"] += 1
        return ToolResult(ok=True, data={"content": fs_content[0]})

    def fs_write_fn(args: dict[str, Any], _ws: Path, _t: float) -> ToolResult:
        calls["write"] += 1
        fs_content[0] = str(args["content"])
        return ToolResult(ok=True, data={"ok": True})

    registry = ToolRegistry(
        [
            ToolBundle(
                ToolSpec(
                    name="demo.quote",
                    version="1",
                    side_effect=SideEffect.NONE,
                    idempotency=Idempotency.NATURAL,
                    readonly=True,
                    args_schema={"type": "object", "properties": {}},
                ),
                quote_fn,
            ),
            ToolBundle(
                ToolSpec(
                    name="demo.fail_ro",
                    version="1",
                    side_effect=SideEffect.NONE,
                    idempotency=Idempotency.NATURAL,
                    readonly=True,
                    args_schema={"type": "object", "properties": {}},
                ),
                fail_fn,
            ),
            ToolBundle(
                ToolSpec(
                    name="fs.read",
                    version="1",
                    side_effect=SideEffect.NONE,
                    idempotency=Idempotency.NATURAL,
                    readonly=True,
                    args_schema={"type": "object", "properties": {}},
                ),
                fs_read_fn,
            ),
            ToolBundle(
                ToolSpec(
                    name="demo.write",
                    version="1",
                    side_effect=SideEffect.REVERSIBLE,
                    idempotency=Idempotency.NATURAL,
                    readonly=False,
                    args_schema={"type": "object", "properties": {}},
                ),
                fs_write_fn,
            ),
        ]
    )

    store = EventStore(tmp_path / "events.db")
    artifacts = ArtifactStore(tmp_path / "artifacts")
    writer = Writer(store, "s_cache", tool_snapshots={"r1": snapshot_tools(registry.specs())})
    cache = ReadOnlyToolCache(ttl_s=60.0)
    executor = Executor(registry, artifacts, writer, workspace=tmp_path, tool_cache=cache)
    try:
        # 1. 外部只读成功：命中缓存，仅调 1 次工具函数，事件仍正常落两次
        assert executor.run_step("r1", Step(id="t1", tool="demo.quote", args={"symbol": "600519"})).ok is True
        assert executor.run_step("r1", Step(id="t2", tool="demo.quote", args={"symbol": "600519"})).ok is True
        assert calls["quote"] == 1

        # 2. 失败不缓存
        assert executor.run_step("r1", Step(id="t3", tool="demo.fail_ro", args={})).ok is False
        assert executor.run_step("r1", Step(id="t4", tool="demo.fail_ro", args={})).ok is False
        assert calls["fail"] == 2

        # 3. 本地 fs.* 不缓存：写后读必须看到最新内容
        o1 = executor.run_step("r1", Step(id="t5", tool="fs.read", args={"path": "a.txt"}))
        executor.run_step("r1", Step(id="t6", tool="demo.write", args={"content": "v2"}))
        o2 = executor.run_step("r1", Step(id="t7", tool="fs.read", args={"path": "a.txt"}))
        assert o1.observations["content"] == "v1"
        assert o2.observations["content"] == "v2"
        assert calls["fs.read"] == 2
    finally:
        store.close()


def test_execution_runs_same_layer_readonly_steps_concurrently_and_preserves_order(tmp_path: Path) -> None:
    lock = threading.Lock()
    in_flight = 0
    max_in_flight = 0
    timeline: list[str] = []

    def slow_ro(args: dict[str, Any], _ws: Path, _t: float) -> ToolResult:
        nonlocal in_flight, max_in_flight
        with lock:
            in_flight += 1
            max_in_flight = max(max_in_flight, in_flight)
            timeline.append(f"start:{args['k']}")
        try:
            time.sleep(0.15)
            return ToolResult(ok=True, data={"k": args["k"]})
        finally:
            with lock:
                in_flight -= 1
                timeline.append(f"end:{args['k']}")

    def write_sink(_args: dict[str, Any], _ws: Path, _t: float) -> ToolResult:
        with lock:
            timeline.append("run:t5")
        return ToolResult(ok=True, data={"done": True})

    registry = ToolRegistry(
        [
            ToolBundle(
                ToolSpec(
                    name="demo.ro",
                    version="1",
                    side_effect=SideEffect.NONE,
                    idempotency=Idempotency.NATURAL,
                    readonly=True,
                    args_schema={"type": "object", "properties": {}},
                ),
                slow_ro,
            ),
            ToolBundle(
                ToolSpec(
                    name="demo.sink",
                    version="1",
                    side_effect=SideEffect.REVERSIBLE,
                    idempotency=Idempotency.NATURAL,
                    readonly=False,
                    args_schema={"type": "object", "properties": {}},
                ),
                write_sink,
            ),
        ]
    )
    store = EventStore(tmp_path / "events.db")
    artifacts = ArtifactStore(tmp_path / "artifacts")
    writer = Writer(store, "s_dag", tool_snapshots={"r_dag": snapshot_tools(registry.specs())})
    executor = Executor(registry, artifacts, writer, workspace=tmp_path)
    execution = Execution(
        executor=executor,
        verifier=Verifier(),
        registry=registry,
        writer=writer,
        policy=CommitmentPolicy(),
    )
    steps = (
        Step(id="t1", tool="demo.ro", args={"k": "t1"}),
        Step(id="t2", tool="demo.ro", args={"k": "t2"}),
        Step(id="t3", tool="demo.ro", args={"k": "t3"}),
        Step(id="t4", tool="demo.ro", args={"k": "t4"}),
        Step(id="t5", tool="demo.sink", args={}, depends_on=("t1", "t2", "t3", "t4")),
    )
    try:
        t0 = time.perf_counter()
        out = execution.run("r_dag", _frozen(steps))
        elapsed = time.perf_counter() - t0
        assert not out.failed and not out.cancelled
        assert list(out.results.keys()) == ["t1", "t2", "t3", "t4", "t5"]
        assert max_in_flight >= 2
        assert timeline[-1] == "run:t5"
        assert elapsed < 0.50, f"expected parallel layer (<0.50s), got {elapsed:.3f}s"
        events = store.read(run_id="r_dag")
        view = project(events)
        assert view.steps["t5"].status == "passed"
    finally:
        store.close()


def test_execution_keeps_write_steps_serial_and_handles_concurrent_failure_deterministically(tmp_path: Path) -> None:
    lock = threading.Lock()
    write_in_flight = 0
    write_max_in_flight = 0

    def slow_write(_args: dict[str, Any], _ws: Path, _t: float) -> ToolResult:
        nonlocal write_in_flight, write_max_in_flight
        with lock:
            write_in_flight += 1
            write_max_in_flight = max(write_max_in_flight, write_in_flight)
        try:
            time.sleep(0.05)
            return ToolResult(ok=True, data={"ok": True})
        finally:
            with lock:
                write_in_flight -= 1

    def ro_step(args: dict[str, Any], _ws: Path, _t: float) -> ToolResult:
        if args["fail"]:
            return ToolResult(ok=False, error_code="not_found", error_message="missing")
        return ToolResult(ok=True, data={"ok": True})

    registry = ToolRegistry(
        [
            ToolBundle(
                ToolSpec(
                    name="demo.w",
                    version="1",
                    side_effect=SideEffect.REVERSIBLE,
                    idempotency=Idempotency.NATURAL,
                    readonly=False,
                    args_schema={"type": "object", "properties": {}},
                ),
                slow_write,
            ),
            ToolBundle(
                ToolSpec(
                    name="demo.ro_check",
                    version="1",
                    side_effect=SideEffect.NONE,
                    idempotency=Idempotency.NATURAL,
                    readonly=True,
                    args_schema={"type": "object", "properties": {}},
                ),
                ro_step,
            ),
        ]
    )
    store = EventStore(tmp_path / "events.db")
    artifacts = ArtifactStore(tmp_path / "artifacts")
    writer = Writer(
        store,
        "s_serial",
        tool_snapshots={"r_w": snapshot_tools(registry.specs()), "r_f": snapshot_tools(registry.specs())},
    )
    executor = Executor(registry, artifacts, writer, workspace=tmp_path)
    execution = Execution(
        executor=executor,
        verifier=Verifier(),
        registry=registry,
        writer=writer,
        policy=CommitmentPolicy(),
    )
    try:
        out_w = execution.run(
            "r_w",
            _frozen((Step(id="w1", tool="demo.w", args={}), Step(id="w2", tool="demo.w", args={}))),
        )
        assert not out_w.failed
        assert write_max_in_flight == 1

        out_f = execution.run(
            "r_f",
            _frozen(
                (
                    Step(id="r1", tool="demo.ro_check", args={"fail": True}),
                    Step(id="r2", tool="demo.ro_check", args={"fail": False}),
                )
            ),
        )
        assert out_f.replan_for is not None or out_f.failed
        assert "r1" in out_f.results
        assert out_f.results["r1"].outcome.ok is False
    finally:
        store.close()
