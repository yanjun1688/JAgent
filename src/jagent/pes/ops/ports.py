"""Ops 跨 I/O 边界端口定义（Docker/OS 运行时与遥测探针）。"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol


@dataclass(frozen=True)
class RuntimeCommandResult:
    ok: bool
    exit_code: int
    stdout: str
    stderr: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "exit_code": self.exit_code,
            "stdout": self.stdout,
            "stderr": self.stderr,
        }


class OpsRuntimePort(Protocol):
    """容器与部署运行时端口。"""

    def compose_up(self, workspace: Path, compose_file: str, *, build: bool = True) -> RuntimeCommandResult: ...

    def compose_down(self, workspace: Path, compose_file: str, *, volumes: bool = False) -> RuntimeCommandResult: ...

    def compose_restart(self, workspace: Path, compose_file: str, *, service: str = "") -> RuntimeCommandResult: ...

    def container_status(self, workspace: Path, compose_file: str) -> RuntimeCommandResult: ...

    def container_logs(self, workspace: Path, compose_file: str, *, tail: int = 80) -> RuntimeCommandResult: ...

    def exec_in_container(
        self, workspace: Path, compose_file: str, *, service: str, cmd: tuple[str, ...]
    ) -> RuntimeCommandResult: ...


class TelemetryProbePort(Protocol):
    """HTTP 探活与 Schema 拉取端口。"""

    def probe_http(self, url: str, *, timeout_s: float = 5.0) -> dict[str, Any]: ...

    def fetch_schema(self, url: str, *, timeout_s: float = 10.0) -> str: ...
