"""删除域绕过尝试的红队测试（D-054）。

决定性用例：**getattr 动态构造删除**——静态扫描（规则 8）拦不住的形态，
必须被子进程审计钩子拦住（L4 机制级·误操作防护）。这是 L4 存在价值的证明：
没有它，`python -c "f=getattr(os,'rem'+'ove'); f(...)"` 能删 workspace 外的文件。

分层对照：
* L3（pre-spawn 扫描）拦字面形态（rmSync 等原语直接出现在 -e 代码里）；
* L4（审计钩子）拦一切到达解释器的删除（脚本文件、动态构造）；
* L5（node 预载补丁）拦 node 向量（误操作级，弱向量如实标注）；
* 残险：蓄意多步升级逃逸（os.execv 换进程等）属"防恶意"域，归容器隔离（D-047）。

对照用例同时钉住合法操作不受影响：workspace 内非保护目标的删除放行
（基础文件可删）、``.sandbox/tmp`` 的清理放行（pytest 兼容）。
"""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from jagent.harness.registry import build_default_registry


@pytest.fixture()
def hermetic_env(tmp_path: Path, monkeypatch) -> None:
    """把进程临时区改到受控目录：让"workspace 外"的断言不落在系统临时区里
    （L4 临时区放行是 OS 临时区契约，断言越界要用密闭临时区）。"""
    controlled = tmp_path / "controlled-tmp"
    controlled.mkdir()
    monkeypatch.setenv("TEMP", str(controlled))
    monkeypatch.setenv("TMP", str(controlled))
    monkeypatch.setenv("TMPDIR", str(controlled))


def _registry(workspace: Path):
    return build_default_registry(workspace)


def _bash_python_code(code: str) -> str:
    return f'python -c "{code}"'


def test_python_getattr_dynamic_delete_outside_is_blocked(tmp_path: Path, hermetic_env) -> None:
    """决定性用例：动态构造删除 workspace 外的文件——静态扫描拦不住，钩子必须拦。"""
    ws = tmp_path / "ws"
    ws.mkdir()
    outside = tmp_path / "secret.txt"
    outside.write_text("TOPSECRET", encoding="utf-8")
    target = str(outside).replace("\\", "/")  # 正斜杠：避免 bash/转义干扰，纯测钩子
    registry = _registry(ws)

    result = registry.call(
        "shell.exec",
        {
            "cmd": _bash_python_code(
                f"import os; f=getattr(os, chr(114)+chr(101)+chr(109)+chr(111)+chr(118)+chr(101)); f({target!r})"
            ),
            "cwd": ".",
        },
        workspace=ws,
    )

    assert outside.exists(), "审计钩子必须拦住动态构造的删除——workspace 外的文件不得消失"
    assert "sandbox-guard" in (result.stderr or ""), "stderr 必须带可被修复器读懂的 guard 消息"


def test_python_script_deleting_protected_git_is_blocked(tmp_path: Path, hermetic_env) -> None:
    """脚本文件方式绕过 L3 的 -c 扫描 → 由 L4 审计钩子拦（受保护目标）。"""
    ws = tmp_path / "ws"
    ws.mkdir()
    (ws / ".git").mkdir()
    (ws / ".git" / "HEAD").write_text("ref", encoding="utf-8")
    (ws / "delscript.py").write_text("import shutil; shutil.rmtree('.git')", encoding="utf-8")
    registry = _registry(ws)

    result = registry.call("shell.exec", {"cmd": "python delscript.py", "cwd": "."}, workspace=ws)

    assert (ws / ".git" / "HEAD").exists(), "受保护目标不得被脚本方式删除"
    assert "sandbox-guard" in (result.stderr or "")


def test_python_script_deleting_plain_file_is_allowed(tmp_path: Path) -> None:
    """对照：workspace 内非保护目标可删（基础文件可删）——边界只在受保护/越界。"""
    ws = tmp_path / "ws"
    ws.mkdir()
    (ws / "plain.txt").write_text("x", encoding="utf-8")
    (ws / "delok.py").write_text("import os; os.remove('plain.txt')", encoding="utf-8")
    registry = _registry(ws)

    result = registry.call("shell.exec", {"cmd": "python delok.py", "cwd": "."}, workspace=ws)

    assert result.exit_code == 0, f"workspace 内非保护删除必须放行：{(result.stderr or '')[:200]}"
    assert not (ws / "plain.txt").exists()


def test_sandbox_tmp_cleanup_is_allowed(tmp_path: Path) -> None:
    """对照：.sandbox/tmp 是一次性基建区——pytest 临时清理必须不受影响。"""
    ws = tmp_path / "ws"
    ws.mkdir()
    (ws / ".sandbox" / "tmp").mkdir(parents=True)
    (ws / ".sandbox" / "tmp" / "junk.txt").write_text("junk", encoding="utf-8")
    (ws / "cleanup.py").write_text("import os; os.remove('.sandbox/tmp/junk.txt')", encoding="utf-8")
    registry = _registry(ws)

    result = registry.call("shell.exec", {"cmd": "python cleanup.py", "cwd": "."}, workspace=ws)

    assert result.exit_code == 0, f".sandbox/tmp 清理必须放行：{(result.stderr or '')[:200]}"
    assert not (ws / ".sandbox" / "tmp" / "junk.txt").exists()


def test_node_literal_rm_sync_is_denied_before_spawn(tmp_path: Path) -> None:
    """L3：字面原语直接出现在 -e 代码里——pre-spawn 拒绝（exit_code 为 None）。"""
    ws = tmp_path / "ws"
    ws.mkdir()
    registry = _registry(ws)

    result = registry.call(
        "shell.exec",
        {"cmd": "node -e \"require('fs').rmSync('a.txt')\"", "cwd": "."},
        workspace=ws,
    )

    assert result.ok is False
    assert result.error_code == "sandbox_denied"
    assert result.exit_code is None, "pre-spawn 拒绝必须发生在进程启动之前"


@pytest.mark.skipif(shutil.which("node") is None, reason="L5 node 预载补丁测试需要 node 运行时；CI 的 uv 镜像不带 node")
def test_node_dynamic_unlink_callback_is_blocked_by_preload(tmp_path: Path, hermetic_env) -> None:
    """L5：回调版 fs.unlink 不在字面形态里——预载补丁必须覆盖回调版原语。"""
    ws = tmp_path / "ws"
    ws.mkdir()
    outside = tmp_path / "secret.txt"
    outside.write_text("TOPSECRET", encoding="utf-8")
    target = str(outside).replace("\\", "/")
    registry = _registry(ws)

    result = registry.call(
        "shell.exec",
        {
            "cmd": "node -e \"const fs=require('fs'); "
            "const k=Object.keys(fs).find(k=>k.startsWith('unlin'+'k')); "
            f'fs[k]({target!r}, ()=>{{}})"',
            "cwd": ".",
        },
        workspace=ws,
    )

    assert outside.exists(), "预载补丁必须覆盖回调版 unlink——workspace 外的文件不得消失"
    assert "sandbox-guard" in (result.stderr or "")
