"""Docker Compose 确定性适配器（路径越界检查 + 参数数组执行 + 输出截断）。"""

from __future__ import annotations

import subprocess
from pathlib import Path

from .ports import RuntimeCommandResult

_MAX_OUTPUT_CHARS = 16000


def validate_compose_path(workspace: Path, compose_file: str) -> Path:
    """校验工作区与 compose_file，防止路径穿越越界。"""
    ws = workspace.resolve()
    if not ws.is_dir():
        raise ValueError(f"工作区目录不存在: {workspace}")
    rel = compose_file.strip() or "docker-compose.yml"
    candidate = (ws / rel).resolve()
    if not candidate.is_relative_to(ws):
        raise ValueError(f"compose_file 越界，必须位于工作区内: {compose_file}")
    if not candidate.is_file():
        raise ValueError(f"找不到 compose 文件: {candidate}")
    return candidate


def _truncate(text: str) -> str:
    if len(text) <= _MAX_OUTPUT_CHARS:
        return text
    return f"{text[:_MAX_OUTPUT_CHARS]}\n...[truncated]"


class DockerComposeAdapter:
    """通过参数数组调用 `docker compose`，禁止 shell=True。"""

    def _run(self, workspace: Path, compose_file: str, args: list[str], *, timeout_s: float) -> RuntimeCommandResult:
        target = validate_compose_path(workspace, compose_file)
        cmd = ["docker", "compose", "-f", str(target), *args]
        try:
            proc = subprocess.run(  # noqa: S603
                cmd,
                cwd=str(workspace.resolve()),
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=timeout_s,
                check=False,
            )
            return RuntimeCommandResult(
                ok=proc.returncode == 0,
                exit_code=proc.returncode,
                stdout=_truncate(proc.stdout.strip()),
                stderr=_truncate(proc.stderr.strip()),
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            return RuntimeCommandResult(ok=False, exit_code=-1, stdout="", stderr=str(exc))

    def compose_up(self, workspace: Path, compose_file: str, *, build: bool = True) -> RuntimeCommandResult:
        args = ["up", "-d", "--build"] if build else ["up", "-d"]
        return self._run(workspace, compose_file, args, timeout_s=300.0)

    def compose_down(self, workspace: Path, compose_file: str, *, volumes: bool = False) -> RuntimeCommandResult:
        args = ["down", "-v"] if volumes else ["down"]
        return self._run(workspace, compose_file, args, timeout_s=90.0)

    def compose_restart(self, workspace: Path, compose_file: str, *, service: str = "") -> RuntimeCommandResult:
        args = ["restart", service] if service.strip() else ["restart"]
        return self._run(workspace, compose_file, args, timeout_s=90.0)

    def container_status(self, workspace: Path, compose_file: str) -> RuntimeCommandResult:
        return self._run(workspace, compose_file, ["ps", "--format", "json"], timeout_s=20.0)

    def container_logs(self, workspace: Path, compose_file: str, *, tail: int = 80) -> RuntimeCommandResult:
        safe_tail = max(1, min(500, int(tail)))
        return self._run(workspace, compose_file, ["logs", "--tail", str(safe_tail), "--no-color"], timeout_s=20.0)

    def exec_in_container(
        self, workspace: Path, compose_file: str, *, service: str, cmd: tuple[str, ...]
    ) -> RuntimeCommandResult:
        svc = service.strip()
        if not svc or not cmd:
            raise ValueError("service 与 cmd 不能为空")
        return self._run(workspace, compose_file, ["exec", "-T", svc, *cmd], timeout_s=120.0)
