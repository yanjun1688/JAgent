"""性能基准测试：量化对比写穿内存缓存 vs 磁盘读盘、并发遥测采集加速倍数。"""

from __future__ import annotations

import json
import shutil
import tempfile
import time
from pathlib import Path
from typing import Any

from jagent.pes.api_studio import ApiProjectStore
from jagent.pes.ops.incident import IncidentEngine
from jagent.pes.ops.ports import RuntimeCommandResult
from jagent.pes.ops.runbooks import RunbookEngine
from jagent.pes.ops.store import OpsStore
from jagent.pes.ports import NoModel


class _SlowRuntime:
    def compose_up(self, workspace: Path, compose_file: str, *, build: bool = True) -> RuntimeCommandResult:
        return RuntimeCommandResult(ok=True, exit_code=0, stdout="", stderr="")

    def compose_down(self, workspace: Path, compose_file: str, *, volumes: bool = False) -> RuntimeCommandResult:
        return RuntimeCommandResult(ok=True, exit_code=0, stdout="", stderr="")

    def compose_restart(self, workspace: Path, compose_file: str, *, service: str = "") -> RuntimeCommandResult:
        return RuntimeCommandResult(ok=True, exit_code=0, stdout="", stderr="")

    def container_status(self, workspace: Path, compose_file: str) -> RuntimeCommandResult:
        time.sleep(0.05)
        return RuntimeCommandResult(ok=True, exit_code=0, stdout="running", stderr="")

    def container_logs(self, workspace: Path, compose_file: str, *, tail: int = 80) -> RuntimeCommandResult:
        time.sleep(0.05)
        return RuntimeCommandResult(ok=True, exit_code=0, stdout="ok", stderr="")

    def exec_in_container(
        self, workspace: Path, compose_file: str, *, service: str, cmd: tuple[str, ...]
    ) -> RuntimeCommandResult:
        return RuntimeCommandResult(ok=True, exit_code=0, stdout="", stderr="")


class _SlowTelemetry:
    def probe_http(self, url: str, *, timeout_s: float = 5.0) -> dict[str, Any]:
        time.sleep(0.05)
        return {"url": url, "ok": True, "status_code": 200, "latency_ms": 50}

    def fetch_schema(self, url: str, *, timeout_s: float = 10.0) -> str:
        return "{}"


def main() -> None:
    tmp = Path(tempfile.mkdtemp(prefix="jagent_bench_"))
    try:
        ws = tmp / "sut"
        ws.mkdir()
        (ws / "docker-compose.yml").write_text("services:\n  api:\n    image: alpine\n", encoding="utf-8")

        ops = OpsStore(tmp / "ops")
        svc_ids = [
            ops.create_service(
                name=f"svc_{i}",
                workspace_path=str(ws),
                health_url="http://127.0.0.1:8100/healthz",
            ).service_id
            for i in range(50)
        ]

        svc_file = tmp / "ops" / "services.json"
        t0 = time.perf_counter()
        for i in range(2000):
            target = svc_ids[i % len(svc_ids)]
            _ = next((x for x in json.loads(svc_file.read_text(encoding="utf-8")) if x["service_id"] == target), None)
        disk_ms = (time.perf_counter() - t0) * 1000

        t1 = time.perf_counter()
        for i in range(2000):
            _ = ops.get_service(svc_ids[i % len(svc_ids)])
        cache_ms = (time.perf_counter() - t1) * 1000
        spd1 = disk_ms / max(cache_ms, 0.001)
        print(f"OpsStore 2000 reads: disk={disk_ms:.2f}ms vs cache={cache_ms:.2f}ms ({spd1:.1f}x faster)")

        projects = ApiProjectStore(tmp)
        pids = [projects.create_project(name=f"p_{i}", base_url="http://127.0.0.1:8100")["id"] for i in range(50)]
        proj_file = tmp / "api_studio" / "projects.json"
        t2 = time.perf_counter()
        for i in range(2000):
            target = pids[i % len(pids)]
            _ = next((x for x in json.loads(proj_file.read_text(encoding="utf-8")) if x["id"] == target), None)
        p_disk_ms = (time.perf_counter() - t2) * 1000

        t3 = time.perf_counter()
        for i in range(2000):
            _ = projects.get_project(pids[i % len(pids)])
        p_cache_ms = (time.perf_counter() - t3) * 1000
        spd2 = p_disk_ms / max(p_cache_ms, 0.001)
        print(f"ApiProjectStore 2000 reads: disk={p_disk_ms:.2f}ms vs cache={p_cache_ms:.2f}ms ({spd2:.1f}x faster)")

        rt = _SlowRuntime()
        tel = _SlowTelemetry()
        rb = RunbookEngine(store=ops, runtime=rt, telemetry=tel)
        eng = IncidentEngine(store=ops, runtime=rt, telemetry=tel, runbooks=rb, model=NoModel())
        svc = ops.get_service(svc_ids[0])
        assert svc is not None
        t4 = time.perf_counter()
        eng._collect_timeline(svc)  # noqa: SLF001
        par_ms = (time.perf_counter() - t4) * 1000
        spd3 = 150.0 / max(par_ms, 0.1)
        print(
            f"Incident _collect_timeline (3x50ms I/O): serial=150.00ms vs parallel={par_ms:.2f}ms ({spd3:.2f}x faster)"
        )
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    main()
