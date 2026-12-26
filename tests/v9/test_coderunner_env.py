"""Wave 1 TDD：跨平台临时沙箱 LocalEphemeralEnv（正反向用例）。"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

from jagent.pes.subagents.coderunner import (
    EnvDestroyedError,
    EnvError,
    ExecutionEnv,
    LocalEphemeralEnv,
    PathEscapedError,
)


def test_env_protocol_utf8_run_and_read_output(tmp_path: Path) -> None:
    with LocalEphemeralEnv(base_dir=tmp_path) as env:
        assert isinstance(env, ExecutionEnv)
        env.write_file(
            "inputs/data.json", json.dumps({"label": "测试中文", "values": [10, 20, 30]}, ensure_ascii=False)
        )
        env.write_file(
            "run.py",
            (
                "import json\n"
                "from pathlib import Path\n"
                "data = json.loads(Path('inputs/data.json').read_text(encoding='utf-8'))\n"
                "out = {'label': data['label'], 'avg': sum(data['values']) / len(data['values'])}\n"
                "Path('outputs').mkdir(exist_ok=True)\n"
                "Path('outputs/summary.json').write_text(json.dumps(out, ensure_ascii=False), encoding='utf-8')\n"
                "print('中文输出:', out['avg'])\n"
            ),
        )
        obs = env.run_python("run.py")
        assert obs.exit_code == 0
        assert obs.timed_out is False
        assert obs.duration_ms >= 0
        assert "中文输出: 20.0" in obs.stdout
        assert "outputs/summary.json" in obs.output_files
        assert "outputs/summary.json" in env.list_files()
        raw = env.read_output("outputs/summary.json")
        assert json.loads(raw.decode("utf-8")) == {"label": "测试中文", "avg": 20.0}
        root = env.root
    assert not root.exists()


def test_env_nonzero_exit_is_observation_not_exception(tmp_path: Path) -> None:
    with LocalEphemeralEnv(base_dir=tmp_path) as env:
        env.write_file("fail.py", "import sys\nprint('err_msg', file=sys.stderr)\nsys.exit(3)\n")
        obs = env.run_python("fail.py")
        assert obs.exit_code == 3
        assert obs.timed_out is False
        assert "err_msg" in obs.stderr


def test_env_destroys_on_exception_and_rejects_after_destroy(tmp_path: Path) -> None:
    captured_root: Path | None = None
    with pytest.raises(RuntimeError, match="boom"), LocalEphemeralEnv(base_dir=tmp_path) as env:
        captured_root = env.root
        env.write_file("a.txt", "hello")
        raise RuntimeError("boom")
    assert captured_root is not None
    assert not captured_root.exists()

    env2 = LocalEphemeralEnv(base_dir=tmp_path)
    root2 = env2.root
    env2.destroy()
    env2.destroy()  # 幂等
    assert not root2.exists()
    with pytest.raises(EnvDestroyedError):
        env2.write_file("x.py", "print(1)")
    with pytest.raises(EnvDestroyedError):
        env2.run_python("x.py")
    with pytest.raises(EnvDestroyedError):
        env2.read_output("x.py")
    with pytest.raises(EnvDestroyedError):
        env2.list_files()


@pytest.mark.parametrize(
    "bad_path",
    [
        "",
        "   ",
        ".",
        "a\x00b",
        "../escape.py",
        "sub/../../escape.py",
        "/etc/passwd",
        "C:/Windows/win.ini",
        "C:rel.txt",
        "foo:bar",
        "CON.txt",
        "sub/nul",
        "dir/file. ",
        "dir/file.",
    ],
)
def test_env_rejects_escaping_or_illegal_paths(tmp_path: Path, bad_path: str) -> None:
    with LocalEphemeralEnv(base_dir=tmp_path) as env:
        with pytest.raises(PathEscapedError):
            env.write_file(bad_path, "x")
        with pytest.raises(PathEscapedError):
            env.read_output(bad_path)


def test_env_rejects_symlink_escape(tmp_path: Path) -> None:
    outside = tmp_path / "host_secret.txt"
    outside.write_text("top-secret", encoding="utf-8")
    with LocalEphemeralEnv(base_dir=tmp_path) as env:
        link_path = env.work_dir / "leak.txt"
        try:
            os.symlink(outside, link_path)
        except OSError:
            pytest.skip("当前系统权限不支持创建符号链接")
        with pytest.raises(PathEscapedError):
            env.read_output("leak.txt")
        with pytest.raises(PathEscapedError):
            env.write_file("leak.txt", "overwrite")


def test_env_scrubs_host_secrets_and_isolates_home_tmp(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LLM_API_KEY", "secret-llm-123")
    monkeypatch.setenv("JAGENT_MCP_API_KEY", "secret-mcp-456")
    with LocalEphemeralEnv(base_dir=tmp_path) as env:
        env.write_file(
            "inspect_env.py",
            (
                "import json, os\n"
                "keys = {k: os.environ.get(k, '') for k in ('LLM_API_KEY', 'JAGENT_MCP_API_KEY', 'HOME', 'TMP', 'TEMP', 'PYTHONUTF8')}\n"
                "print(json.dumps(keys))\n"
            ),
        )
        obs = env.run_python("inspect_env.py")
        assert obs.exit_code == 0
        assert "secret-llm-123" not in obs.stdout
        assert "secret-mcp-456" not in obs.stdout
        info = json.loads(obs.stdout)
        assert info["LLM_API_KEY"] == ""
        assert info["JAGENT_MCP_API_KEY"] == ""
        assert info["PYTHONUTF8"] == "1"
        sandbox_tmp = str((env.root / ".sandbox_tmp").resolve())
        assert Path(info["HOME"]).resolve() == Path(sandbox_tmp)
        assert Path(info["TMP"]).resolve() == Path(sandbox_tmp)
        assert Path(info["TEMP"]).resolve() == Path(sandbox_tmp)


def test_env_timeout_kills_process_tree_and_cleans_up(tmp_path: Path) -> None:
    with LocalEphemeralEnv(base_dir=tmp_path) as env:
        env.write_file(
            "hang.py",
            (
                "import subprocess, sys, time\n"
                "p = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(30)'])\n"
                "time.sleep(30)\n"
            ),
        )
        t0 = time.monotonic()
        obs = env.run_python("hang.py", timeout_s=0.4)
        elapsed = time.monotonic() - t0
        assert obs.timed_out is True
        assert obs.exit_code != 0
        assert elapsed < 5.0
        root = env.root
    assert not root.exists()


def test_env_destroys_readonly_files_and_checks_read_bounds(tmp_path: Path) -> None:
    with LocalEphemeralEnv(base_dir=tmp_path) as env:
        env.write_file(
            "make_ro.py",
            (
                "import os\n"
                "from pathlib import Path\n"
                "p = Path('ro.txt')\n"
                "p.write_text('readonly', encoding='utf-8')\n"
                "os.chmod(p, 0o444)\n"
                "Path('big.bin').write_bytes(b'x' * 100)\n"
            ),
        )
        obs = env.run_python("make_ro.py")
        assert obs.exit_code == 0
        with pytest.raises(EnvError):
            env.read_output("big.bin", max_bytes=50)
        with pytest.raises(FileNotFoundError):
            env.read_output("missing.txt")
        with pytest.raises(EnvError):
            env.run_python("missing.py")
        with pytest.raises(ValueError):
            env.run_python("make_ro.py", timeout_s=0.0)
        root = env.root
    assert not root.exists()
    assert subprocess.CompletedProcess  # keep module usage explicit if needed
    assert sys.executable
