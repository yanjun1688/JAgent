"""本地进程运行时适配器（当 Docker Daemon 未启动时用于受控部署与进程治理）。"""

from __future__ import annotations

import contextlib
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

from .ports import RuntimeCommandResult

_PID_FILE = ".jagent_ops.pid"
_LOG_FILE = ".jagent_ops.log"
_MAX_OUTPUT_CHARS = 16000


def _resolve_django_python(ws: Path | None = None) -> str:
    clean_env = {k: v for k, v in os.environ.items() if k not in ("VIRTUAL_ENV", "PYTHONHOME")}
    if "PATH" in clean_env:
        parts = [p for p in clean_env["PATH"].split(os.pathsep) if ".venv" not in p.lower()]
        clean_env["PATH"] = os.pathsep.join(parts)
    candidates: list[str | None] = []
    if ws is not None:
        candidates.extend([str(ws / ".venv" / "Scripts" / "python.exe"), str(ws / ".venv" / "bin" / "python")])
    candidates.extend([shutil.which("python", path=clean_env.get("PATH")), shutil.which("python"), sys.executable])
    for cand in candidates:
        if not cand or not Path(cand).is_file():
            continue
        probe = subprocess.run(  # noqa: S603
            [cand, "-c", "import django, rest_framework"],
            env=clean_env,
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        if probe.returncode == 0:
            return cand
    return shutil.which("python", path=clean_env.get("PATH")) or sys.executable


def _is_pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    if os.name == "nt":
        bin_path = shutil.which("tasklist") or "tasklist"
        proc = subprocess.run(  # noqa: S603
            [bin_path, "/FI", f"PID eq {pid}", "/NH"],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        return str(pid) in proc.stdout
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def _kill_pid(pid: int) -> None:
    if pid <= 0:
        return
    if os.name == "nt":
        bin_path = shutil.which("taskkill") or "taskkill"
        subprocess.run(  # noqa: S603
            [bin_path, "/F", "/T", "/PID", str(pid)],
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
        return
    with contextlib.suppress(OSError):
        os.kill(pid, 15)


def validate_local_workspace(workspace: Path) -> Path:
    ws = workspace.resolve()
    if not ws.is_dir():
        raise ValueError(f"工作区目录不存在: {workspace}")
    if not (ws / "manage.py").is_file():
        raise ValueError(f"local_process 模式要求工作区存在 manage.py: {ws}")
    return ws


class LocalProcessAdapter:
    """通过参数数组在本地启动/停止/探活 Django/Python 服务。"""

    def __init__(self, *, port: int = 8100) -> None:
        self.port = port

    def _read_pid(self, ws: Path) -> int:
        p = ws / _PID_FILE
        if not p.is_file():
            return 0
        try:
            return int(p.read_text(encoding="utf-8").strip())
        except (OSError, ValueError):
            return 0

    def _run_manage(self, ws: Path, py: str, args: list[str]) -> RuntimeCommandResult:
        proc = subprocess.run(  # noqa: S603
            [py, "manage.py", *args],
            cwd=str(ws),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=120,
            check=False,
        )
        return RuntimeCommandResult(
            ok=proc.returncode == 0,
            exit_code=proc.returncode,
            stdout=proc.stdout[:_MAX_OUTPUT_CHARS].strip(),
            stderr=proc.stderr[:_MAX_OUTPUT_CHARS].strip(),
        )

    def compose_up(self, workspace: Path, compose_file: str, *, build: bool = True) -> RuntimeCommandResult:
        ws = validate_local_workspace(workspace)
        self.compose_down(ws, compose_file)
        (ws / "data").mkdir(exist_ok=True)
        py = _resolve_django_python(ws)
        mig = self._run_manage(ws, py, ["migrate", "--noinput"])
        if not mig.ok:
            return mig
        seed = self._run_manage(ws, py, ["seed_demo", "--if-empty"])
        if not seed.ok:
            return seed
        log_path = ws / _LOG_FILE
        with log_path.open("a", encoding="utf-8") as log_f:
            proc = subprocess.Popen(  # noqa: S603
                [py, "manage.py", "runserver", f"127.0.0.1:{self.port}", "--noreload"],
                cwd=str(ws),
                stdout=log_f,
                stderr=subprocess.STDOUT,
            )
        time.sleep(0.5)
        if proc.poll() is not None:
            return RuntimeCommandResult(
                ok=False, exit_code=proc.returncode or 1, stdout="", stderr="runserver 提前退出"
            )
        (ws / _PID_FILE).write_text(str(proc.pid), encoding="utf-8")
        return RuntimeCommandResult(ok=True, exit_code=0, stdout=f"started pid={proc.pid} port={self.port}", stderr="")

    def compose_down(self, workspace: Path, compose_file: str, *, volumes: bool = False) -> RuntimeCommandResult:
        ws = validate_local_workspace(workspace)
        pid = self._read_pid(ws)
        if pid:
            _kill_pid(pid)
        pid_file = ws / _PID_FILE
        if pid_file.is_file():
            pid_file.unlink()
        if volumes:
            db_file = ws / "data" / "db.sqlite3"
            if db_file.is_file():
                db_file.unlink()
        return RuntimeCommandResult(ok=True, exit_code=0, stdout=f"stopped pid={pid}", stderr="")

    def compose_restart(self, workspace: Path, compose_file: str, *, service: str = "") -> RuntimeCommandResult:
        self.compose_down(workspace, compose_file)
        return self.compose_up(workspace, compose_file, build=False)

    def container_status(self, workspace: Path, compose_file: str) -> RuntimeCommandResult:
        ws = validate_local_workspace(workspace)
        pid = self._read_pid(ws)
        alive = _is_pid_alive(pid)
        state = "running" if alive else "stopped"
        return RuntimeCommandResult(
            ok=alive,
            exit_code=0 if alive else 1,
            stdout=f'[{{"Name":"{ws.name}","State":"{state}","Pid":{pid}}}]',
            stderr="" if alive else "local process not running",
        )

    def container_logs(self, workspace: Path, compose_file: str, *, tail: int = 80) -> RuntimeCommandResult:
        ws = validate_local_workspace(workspace)
        log_path = ws / _LOG_FILE
        if not log_path.is_file():
            return RuntimeCommandResult(ok=True, exit_code=0, stdout="(empty log)", stderr="")
        lines = log_path.read_text(encoding="utf-8", errors="replace").splitlines()
        return RuntimeCommandResult(ok=True, exit_code=0, stdout="\n".join(lines[-max(1, tail) :]), stderr="")

    def exec_in_container(
        self, workspace: Path, compose_file: str, *, service: str, cmd: tuple[str, ...]
    ) -> RuntimeCommandResult:
        ws = validate_local_workspace(workspace)
        py = _resolve_django_python(ws)
        actual = [py if i == 0 and part == "python" else part for i, part in enumerate(cmd)]
        proc = subprocess.run(  # noqa: S603
            actual,
            cwd=str(ws),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=120,
            check=False,
        )
        return RuntimeCommandResult(
            ok=proc.returncode == 0,
            exit_code=proc.returncode,
            stdout=proc.stdout[:_MAX_OUTPUT_CHARS].strip(),
            stderr=proc.stderr[:_MAX_OUTPUT_CHARS].strip(),
        )
