"""跨 I/O 临时执行环境抽象与 Tier-1 本地隔离沙箱。

执行环境分三个梯度演进：
* Tier 1（当前实现）：`LocalEphemeralEnv` —— 临时目录 + 子进程 + 最小环境变量白名单（零外部依赖，防误操作）；
* Tier 2（后续按需）：`DockerEphemeralEnv` —— 一次性容器（`--rm --network=none`），强系统级隔离；
* Tier 3（远期扩展）：MicroVM —— 多租户公网部署的内核级隔离。

上层循环只依赖 `ExecutionEnv(Protocol)`，换档隔离等级不改业务编排代码。
"""

from __future__ import annotations

import contextlib
import math
import os
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Callable, Sequence
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Any, Protocol, runtime_checkable

from .contracts import DEFAULT_EXEC_TIMEOUT_S, DEFAULT_MAX_OUTPUT_BYTES, ExecObservation

_RESERVED_NAMES = frozenset(
    {
        "con",
        "prn",
        "aux",
        "nul",
        *(f"com{i}" for i in range(1, 10)),
        *(f"lpt{i}" for i in range(1, 10)),
    }
)

_WINDOWS_ENV_ALLOWLIST = (
    "PATH",
    "SYSTEMROOT",
    "COMSPEC",
    "PATHEXT",
    "WINDIR",
    "OS",
    "NUMBER_OF_PROCESSORS",
    "PROCESSOR_ARCHITECTURE",
)
_POSIX_ENV_ALLOWLIST = ("PATH", "LANG", "LC_ALL")


class EnvError(RuntimeError):
    """临时执行环境操作失败。"""


class PathEscapedError(EnvError):
    """路径越出隔离工作区或命中非法/保留名。"""


class EnvDestroyedError(EnvError):
    """环境已销毁，拒绝后续读写或执行。"""


@runtime_checkable
class ExecutionEnv(Protocol):
    """临时代码执行环境的唯一跨 I/O 边界协议。"""

    def write_file(self, rel_path: str, content: str | bytes) -> str: ...

    def run_python(
        self,
        script_rel_path: str,
        *,
        args: Sequence[str] = (),
        timeout_s: float = DEFAULT_EXEC_TIMEOUT_S,
        cancel: threading.Event | None = None,
    ) -> ExecObservation: ...

    def read_output(self, rel_path: str, *, max_bytes: int = DEFAULT_MAX_OUTPUT_BYTES) -> bytes: ...

    def list_files(self) -> tuple[str, ...]: ...

    def destroy(self) -> None: ...

    def __enter__(self) -> ExecutionEnv: ...

    def __exit__(self, exc_type: object, exc: object, tb: object) -> None: ...


class LocalEphemeralEnv:
    """Tier-1 本地临时目录 + 子进程执行环境（兼容 Windows / Linux）。"""

    def __init__(
        self,
        *,
        base_dir: str | Path | None = None,
        python_executable: str | None = None,
        max_stdout_chars: int = 64_000,
    ) -> None:
        if max_stdout_chars < 1:
            raise ValueError(f"max_stdout_chars must be >= 1, got {max_stdout_chars}")
        parent = Path(base_dir) if base_dir is not None else None
        if parent is not None:
            parent.mkdir(parents=True, exist_ok=True)
        self._root = Path(tempfile.mkdtemp(prefix="jagent_cr_", dir=parent)).resolve()
        self._work_dir = (self._root / "work").resolve()
        self._tmp_dir = (self._root / ".sandbox_tmp").resolve()
        self._work_dir.mkdir(parents=True, exist_ok=True)
        self._tmp_dir.mkdir(parents=True, exist_ok=True)
        self._python = python_executable or sys.executable
        self._max_stdout_chars = max_stdout_chars
        self._destroyed = False

    @property
    def root(self) -> Path:
        return self._root

    @property
    def work_dir(self) -> Path:
        return self._work_dir

    def write_file(self, rel_path: str, content: str | bytes) -> str:
        self._ensure_alive()
        target = self._resolve_path(rel_path, for_write=True)
        if target.exists() and target.is_dir():
            raise PathEscapedError(f"cannot overwrite directory: {rel_path!r}")
        target.parent.mkdir(parents=True, exist_ok=True)
        data = content.encode("utf-8") if isinstance(content, str) else bytes(content)
        target.write_bytes(data)
        return target.relative_to(self._work_dir).as_posix()

    def run_python(
        self,
        script_rel_path: str,
        *,
        args: Sequence[str] = (),
        timeout_s: float = DEFAULT_EXEC_TIMEOUT_S,
        cancel: threading.Event | None = None,
    ) -> ExecObservation:
        self._ensure_alive()
        timeout = _validate_timeout(timeout_s)
        script = self._resolve_path(script_rel_path, for_write=False)
        if not script.is_file():
            raise EnvError(f"script not found: {script_rel_path!r}")
        rel_posix = script.relative_to(self._work_dir).as_posix()
        argv = [self._python, rel_posix, *_validate_args(args)]
        started = time.monotonic()
        stdout_bytes, stderr_bytes, exit_code, timed_out = self._exec_process(argv, timeout, cancel=cancel)
        duration_ms = max(0, int((time.monotonic() - started) * 1000))
        return ExecObservation(
            script_path=rel_posix,
            exit_code=exit_code,
            stdout=_decode_clip(stdout_bytes, self._max_stdout_chars),
            stderr=_decode_clip(stderr_bytes, self._max_stdout_chars),
            duration_ms=duration_ms,
            timed_out=timed_out,
            output_files=self.list_files(),
        )

    def read_output(self, rel_path: str, *, max_bytes: int = DEFAULT_MAX_OUTPUT_BYTES) -> bytes:
        self._ensure_alive()
        if isinstance(max_bytes, bool) or max_bytes < 1:
            raise ValueError(f"max_bytes must be >= 1, got {max_bytes!r}")
        target = self._resolve_path(rel_path, for_write=False)
        if not target.exists():
            raise FileNotFoundError(f"output file not found: {rel_path!r}")
        if not target.is_file():
            raise EnvError(f"output path is not a file: {rel_path!r}")
        size = target.stat().st_size
        if size > max_bytes:
            raise EnvError(f"output file {rel_path!r} exceeds max_bytes ({size} > {max_bytes})")
        data = target.read_bytes()
        if len(data) > max_bytes:
            raise EnvError(f"output file {rel_path!r} exceeds max_bytes ({len(data)} > {max_bytes})")
        return data

    def list_files(self) -> tuple[str, ...]:
        self._ensure_alive()
        files: list[str] = []
        for path in sorted(self._work_dir.rglob("*")):
            if not path.is_file() or path.is_symlink():
                continue
            rel = path.relative_to(self._work_dir)
            if "__pycache__" in rel.parts:
                continue
            files.append(rel.as_posix())
        return tuple(files)

    def destroy(self) -> None:
        if self._destroyed:
            return
        self._destroyed = True
        if not self._root.exists():
            return
        last_err: OSError | None = None
        for attempt in range(5):
            try:
                shutil.rmtree(self._root, onerror=_handle_remove_readonly)
                return
            except FileNotFoundError:
                return
            except OSError as exc:
                last_err = exc
                time.sleep(0.02 * (attempt + 1))
        if self._root.exists() and last_err is not None:
            raise EnvError(f"failed to destroy sandbox {self._root}: {last_err}") from last_err

    def __enter__(self) -> LocalEphemeralEnv:
        self._ensure_alive()
        return self

    def __exit__(self, exc_type: object, exc: object, tb: object) -> None:
        self.destroy()

    # -------------------------------------------------------------- internals --
    def _ensure_alive(self) -> None:
        if self._destroyed:
            raise EnvDestroyedError(f"execution environment already destroyed: {self._root}")

    def _resolve_path(self, rel_path: str, *, for_write: bool) -> Path:
        rel = _validate_relative(rel_path)
        raw_target = self._work_dir / rel
        if raw_target.is_symlink():
            resolved_link = raw_target.resolve()
            if not _within_dir(self._work_dir, resolved_link):
                raise PathEscapedError(f"symlink escapes workspace: {rel_path!r}")
        if for_write:
            self._check_parent_chain(rel, rel_path)
        try:
            candidate = raw_target.resolve()
        except (OSError, RuntimeError) as exc:
            raise PathEscapedError(f"cannot resolve path: {rel_path!r}") from exc
        if not _within_dir(self._work_dir, candidate) or candidate == self._work_dir:
            raise PathEscapedError(f"path escapes workspace: {rel_path!r}")
        return candidate

    def _check_parent_chain(self, rel: str, raw: str) -> None:
        cursor = self._work_dir
        for part in PurePosixPath(rel).parts[:-1]:
            cursor = cursor / part
            if (cursor.exists() or cursor.is_symlink()) and not _within_dir(self._work_dir, cursor.resolve()):
                raise PathEscapedError(f"parent path escapes workspace: {raw!r}")

    def _build_env(self) -> dict[str, str]:
        allow = _WINDOWS_ENV_ALLOWLIST if os.name == "nt" else _POSIX_ENV_ALLOWLIST
        env = {key: os.environ[key] for key in allow if key in os.environ}
        tmp_str = str(self._tmp_dir)
        env["PYTHONUTF8"] = "1"
        env["PYTHONIOENCODING"] = "utf-8"
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        env["HOME"] = tmp_str
        env["USERPROFILE"] = tmp_str
        env["TMP"] = tmp_str
        env["TEMP"] = tmp_str
        env["TMPDIR"] = tmp_str
        return env

    def _exec_process(
        self,
        argv: list[str],
        timeout_s: float,
        *,
        cancel: threading.Event | None = None,
    ) -> tuple[bytes, bytes, int, bool]:
        popen_kwargs: dict[str, Any] = {
            "cwd": str(self._work_dir),
            "env": self._build_env(),
            "stdout": subprocess.PIPE,
            "stderr": subprocess.PIPE,
            "shell": False,
        }
        if sys.platform == "win32":
            popen_kwargs["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP
        else:
            popen_kwargs["start_new_session"] = True
        proc = subprocess.Popen(argv, **popen_kwargs)  # noqa: S603
        stdout_bytes, stderr_bytes, timed_out, cancelled = _communicate_with_cancel(proc, timeout_s, cancel)
        exit_code = proc.returncode if proc.returncode is not None else -1
        if (timed_out or cancelled) and exit_code == 0:
            exit_code = -1
        return stdout_bytes, stderr_bytes, int(exit_code), timed_out


def _drain_after_kill(proc: subprocess.Popen[bytes]) -> tuple[bytes, bytes]:
    _kill_process_tree(proc)
    try:
        out, err = proc.communicate(timeout=5)
    except subprocess.TimeoutExpired:
        return b"", b""
    return out or b"", err or b""


def _communicate_with_cancel(
    proc: subprocess.Popen[bytes],
    timeout_s: float,
    cancel: threading.Event | None,
) -> tuple[bytes, bytes, bool, bool]:
    if cancel is None:
        try:
            out, err = proc.communicate(timeout=timeout_s)
            return out or b"", err or b"", False, False
        except subprocess.TimeoutExpired:
            out, err = _drain_after_kill(proc)
            return out, err, True, False
    deadline = time.monotonic() + timeout_s
    while True:
        if cancel.is_set():
            out, err = _drain_after_kill(proc)
            return out, err, False, True
        step = min(0.1, max(0.0, deadline - time.monotonic()))
        try:
            out, err = proc.communicate(timeout=step)
            return out or b"", err or b"", False, False
        except subprocess.TimeoutExpired:
            if time.monotonic() >= deadline:
                out, err = _drain_after_kill(proc)
                return out, err, True, False


def _validate_relative(rel_path: str) -> str:
    if not isinstance(rel_path, str) or not rel_path.strip() or "\x00" in rel_path:
        raise PathEscapedError(f"invalid relative path: {rel_path!r}")
    rel = rel_path.replace("\\", "/")
    win = PureWindowsPath(rel)
    if PurePosixPath(rel).is_absolute() or win.is_absolute() or win.drive or ":" in rel:
        raise PathEscapedError(f"absolute or drive path is not allowed: {rel_path!r}")
    parts = PurePosixPath(rel).parts
    if not parts or rel in (".", "./") or ".." in parts:
        raise PathEscapedError(f"path traversal is not allowed: {rel_path!r}")
    for part in parts:
        if part != part.rstrip(" ."):
            raise PathEscapedError(f"trailing space or dot is not allowed: {rel_path!r}")
        if part.split(".", 1)[0].casefold() in _RESERVED_NAMES:
            raise PathEscapedError(f"reserved device name is not allowed: {rel_path!r}")
    return rel


def _within_dir(root: Path, candidate: Path) -> bool:
    try:
        norm_root = os.path.normcase(str(root))
        norm_target = os.path.normcase(str(candidate))
        return os.path.commonpath([norm_root, norm_target]) == norm_root
    except ValueError:
        return False


def _validate_timeout(timeout_s: float) -> float:
    if isinstance(timeout_s, bool) or not isinstance(timeout_s, (int, float)):
        raise ValueError(f"timeout_s must be a positive number, got {timeout_s!r}")
    value = float(timeout_s)
    if not math.isfinite(value) or value <= 0.0:
        raise ValueError(f"timeout_s must be a positive finite number, got {timeout_s!r}")
    return value


def _validate_args(args: Sequence[str]) -> list[str]:
    out: list[str] = []
    for arg in args:
        if not isinstance(arg, str) or "\x00" in arg:
            raise ValueError(f"invalid command argument: {arg!r}")
        out.append(arg)
    return out


def _decode_clip(data: bytes, max_chars: int) -> str:
    text = data.decode("utf-8", errors="replace")
    return text if len(text) <= max_chars else text[:max_chars] + "\n...[truncated]"


def _kill_process_tree(proc: subprocess.Popen[bytes]) -> None:
    if sys.platform == "win32":
        taskkill = shutil.which("taskkill")
        if taskkill:
            with contextlib.suppress(OSError, subprocess.SubprocessError):
                subprocess.run(  # noqa: S603
                    [taskkill, "/F", "/T", "/PID", str(proc.pid)],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    timeout=5,
                    check=False,
                )
    else:
        with contextlib.suppress(OSError):
            os.killpg(proc.pid, signal.SIGKILL)
    with contextlib.suppress(OSError):
        proc.kill()


def _handle_remove_readonly(func: Callable[[str], Any], path: str, _exc_info: Any) -> None:
    try:
        os.chmod(path, stat.S_IWRITE | stat.S_IREAD)
        func(path)
    except OSError:
        raise
