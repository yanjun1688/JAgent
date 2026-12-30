"""G-06 v2 · `shell.exec` 的命令体沙箱（POSIX 统一底座，D-037）。

`shell.exec` 的执行底座在两平台都是 `bash -c`（Windows 用 Git for Windows
自带的 bash），所以命令体的静态检查只有**一套 POSIX 语义**：`type ..\\..\\x`
这类 cmd 拼写不是白名单成员，`C:/Windows/...`、`//server/share`、`/etc/passwd`
照样越出 workspace（红队 RT-08，P0）。这里在**启动进程之前**对命令体做一次
确定性的静态检查。

设计约束：

* `check_command` 是纯函数，不启动进程、不写盘、不读环境变量，因此可以单测；
* 判断只依赖「命令文本 + workspace（+ 可选 cwd）」三样东西；
* 拒绝时给用户一句话（``reason``），给日志一段细节（``detail``）；
* 只在 registry 里接线，不改变 `ToolResult` 的语义：非零退出仍是观测，
  沙箱拒绝才是 ``sandbox_denied``。

覆盖的规则
----------

1. 绝对路径：盘符路径（``C:/...``）、UNC（``//server/share``）、
   POSIX 绝对路径（``/etc/passwd``，含 ``/etc`` 这类单段根目录）；
2. 父目录逃逸：token 里出现 ``..`` 路径段时，解析结果必须仍在 workspace 内，
   所以 ``a/../b`` 合法，``../../x`` 被拒；
3. 符号链接逃逸：相对路径 token 用 ``Path.resolve()`` 跟随符号链接后再判包含关系；
4. 环境变量展开：``%VAR%``、``$HOME``、``${VAR}``、``$(...)``、``$env:...``、
   ``~`` 一律拒绝——展开发生在沙箱之外，静态检查无法知道它指向哪；
5. 反斜杠：引号外出现即拒绝——POSIX bash 里它是转义符，静态检查无法可靠解析
   ``\\..\\`` 这类拼写，宁多拒；引号内是字面量；
6. 重定向目标：``>`` / ``>>`` / ``<`` 后面的路径走 1–3 的同一套检查；
7. 命令白名单：只允许 ``python``、``pytest``、``node``、``npm``、``npx``、``git``、
   ``echo``、``cat``、``ls``、``which``、``grep``（D-084：skill 工作流命令如
   ``npx skills find``；放行 ≠ 豁免审批——``shell.exec`` 恒 gated）；复合命令
   （``&&``、``|``、``;``、换行）的每一段都单独检查第一 token（``;`` 在 bash 里
   确实是分隔符；换行按分隔符处理：宁可多拒，不可漏拒）；
8. 解释器删除原语与逃逸旗标（D-054）：``python -c`` / ``node -e`` 的代码里出现
   删除操作（os.remove / shutil.rmtree / unlinkSync / rimraf …）→ 拒——删除必须
   经 ``fs.delete`` 工具；python 的 ``-S/-E/-I/-X``（使子进程审计钩子失效）与
   ``node -r/--require``（预载任意脚本）→ 拒；``git clean`` 只放行
   ``-n/--dry-run`` 形态。配套的子进程审计钩子（机制级·误操作防护）由
   ``scrub_env`` 注入，见 ``ensure_guard_files``。

**挡不住的（诚实说明）**：这是「防误操作」，不是「防恶意」的安全边界。

* 解释器代码参数的**读/写**不做语义检查：``python -c "open('/etc/x')"`` 能读、
  ``open('/etc/x','w')`` 能写任意路径——**删除域已单独收口**（规则 8 + 子进程
  审计钩子，D-054），读/写仍归容器隔离（D-047）。
* 白名单二进制自身的越界能力：``git --git-dir=...``、``git config core.pager=...``、
  ``npm exec``、``node --eval`` 等。
* 硬链接：``Path.resolve()`` 只解析符号链接；workspace 内的硬链接可以指向外部文件。
* TOCTOU：检查与 ``subprocess.run`` 之间文件系统可被替换（检查不是原子操作）。
* ``check_command`` 看的是 shell 命令行文本，不做 bash 的完整展开
  （通配符、brace expansion 等）；遇到看不懂的形态按「拒绝」处理。
* 命令体内部的重定向（例如 ``python -c "open('x','w')"``）完全看不到。
* 超时只杀直接子进程（``bash -c`` 单命令在 POSIX 上通常 exec 成 payload 进程，
  等效；Windows 下 bash 的孙进程可能存活）——进程级收口归 ToolBackend/Docker。

真正的隔离（独立用户、Job Object、容器、只读挂载）不在本模块范围内。
"""

from __future__ import annotations

import ast
import json
import os
import re
import sys
from dataclasses import dataclass
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Sequence

from ..contracts import DEFAULT_PROTECT_RULES, ProtectRule

#: 允许被调用的命令名（不含扩展名，大小写不敏感）。
#: 其余二进制一律拒绝：``rm``、``sh``、``bash``、``powershell``、``cmd``、
#: 以及 v1 的 cmd 内建（``type``/``dir``/``where``/``findstr``，D-037 退出）。
ALLOWED_BINARIES = frozenset(
    {
        "python",
        "pytest",
        "node",
        "npm",
        "npx",
        "git",
        "echo",
        "cat",
        "ls",
        "which",
        "grep",
        "ego-browser",
    }
)

#: 可执行文件后缀，比较白名单前剥掉。
_EXE_SUFFIXES = (".exe", ".cmd", ".bat", ".com")

#: 命令分隔符：每一段的第一 token 都要重新过白名单。
_SEPARATORS = frozenset({";", "|", "&"})

#: 重定向操作符（含带 fd 号的写法，如 ``2>``、``1>>``）。
_REDIRECT_RE = re.compile(r"^(?:[0-9]+)?(?:>>?|<)$")

#: 盘符绝对路径：``C:\`` / ``C:/``。
_DRIVE_ABSOLUTE_RE = re.compile(r"^[A-Za-z]:[\\/]")

#: 盘符相对路径：``C:foo``（相对「该盘当前目录」，无法证明在 workspace 内）。
_DRIVE_RELATIVE_RE = re.compile(r"^[A-Za-z]:")

#: POSIX 绝对路径：``/etc/passwd``、``/usr/bin`` 这类多段路径。
_POSIX_ABSOLUTE_RE = re.compile(r"^/(?:[^/\\]+[\\/])")

#: 常见 POSIX 根目录的单段写法（``/etc``、``/tmp``）。
_POSIX_ROOTS = frozenset(
    {
        "bin",
        "boot",
        "dev",
        "etc",
        "home",
        "media",
        "mnt",
        "opt",
        "proc",
        "root",
        "sbin",
        "srv",
        "sys",
        "tmp",
        "usr",
        "var",
    }
)

#: cmd.exe / PowerShell 的环境变量写法。
_ENV_PERCENT_RE = re.compile(r"%[A-Za-z_][A-Za-z0-9_]*%")
_ENV_DOLLAR_RE = re.compile(r"\$(?:env:|[A-Za-z_{(])")

#: 出现这些字符的 token 不是「路径参数」（是代码片段、正则、URL 等）。
_NON_PATH_CHARS = frozenset("(){}[]'\"$%&|;<=>")

#: scrub_env 需要改写/去重的环境变量名（Windows 环境变量大小写不敏感）。
_SCRUBBED_KEYS = frozenset({"HOME", "USERPROFILE", "TEMP", "TMP"})
#: 密钥类环境变量不进子进程：stdout → 事件 → 产物库是永久泄露链（RVW-05）。
_SECRET_KEY_PARTS = ("KEY", "TOKEN", "SECRET", "PASSWORD")

# --------------------------------------------------------------------------- #
# 规则 8（D-054）：解释器删除原语与逃逸旗标——删除必须经 fs.delete 工具
# --------------------------------------------------------------------------- #

#: python 代码里的删除原语（AST Call 的属性名）：os.remove/os.unlink、
#: shutil.rmtree、Path.unlink/rmdir 都以这些属性名出现。别名调用
#: （``f = os.remove; f(x)``）静态扫不到——由子进程审计钩子兜底（机制级）。
_PY_DELETE_ATTRS = frozenset({"remove", "unlink", "rmdir", "rmtree"})
#: node/npm 的删除原语（保守 token 扫描——JS 无标准审计面，宁多拒）。
_JS_DELETE_PRIMITIVES = ("unlinkSync", "rmSync", "rmdirSync", "rimraf", "fs.rm")
#: 会让子进程审计钩子失效的 python 旗标（-S 跳过 site / -E 忽略环境 /
#: -I 隔离模式 / -X 扩展开关）——出现即拒（宁多拒）。
_PYTHON_ESCAPE_FLAGS = frozenset({"-S", "-E", "-I", "-X"})
#: git clean 只有纯 dry-run 形态放行；其余 token 一出现即拒（宁多拒）。
_SAFE_CLEAN_FLAGS = frozenset({"-n", "--dry-run", "-q", "--quiet"})


def is_absolute_spelling(text: str) -> bool:
    """平台无关的「绝对路径拼写」判定：POSIX `/...`、Windows 盘符/UNC 都算。

    `Path.is_absolute()` 只懂当前平台的语义（Windows 上 `/etc` 不算绝对、
    Linux 上 `C:/x` 不算绝对）；跨平台日志重放与工具路径检查需要把两种
    拼写都认出来。
    """
    pure_posix = PurePosixPath(text)
    pure_windows = PureWindowsPath(text)
    return pure_posix.is_absolute() or pure_windows.is_absolute() or bool(pure_windows.drive)


@dataclass(frozen=True)
class SandboxVerdict:
    """一次命令体检查的结论。

    ``ok`` 为假时 ``reason`` 是一句给用户看的话，``detail`` 是给日志的细节
    （token、解析结果、异常类型等），两者都不含命令的输出。
    """

    ok: bool
    reason: str = ""
    detail: str = ""


_OK = SandboxVerdict(ok=True)


def _check_interpreter_token(current_exec: str, token: str) -> tuple[SandboxVerdict | None, str]:
    """校验 python/node 解释器旗标（含合并短旗标与紧贴内联代码参数）。"""
    if current_exec == "python":
        is_short = token.startswith("-") and not token.startswith("--")
        if (
            token in _PYTHON_ESCAPE_FLAGS
            or token.startswith("-X")
            or (is_short and any(c in "SEIX" for c in token[1:]))
        ):
            return (
                _deny(
                    f"解释器旗标 {token!r} 会使审计钩子失效（-S/-E/-I/-X），已拒绝执行",
                    f"escape-flag token={token!r}",
                ),
                "",
            )
        if is_short and "c" in token[1:]:
            after_c = token[token.index("c", 1) + 1 :]
            if after_c:
                return _check_code_token(after_c, "py"), ""
            return None, "py"
        return None, ""
    if token in ("-e", "--eval", "-p", "--print"):
        return None, "js"
    for prefix in ("--eval=", "--print=", "-e", "-p"):
        if token.startswith(prefix) and len(token) > len(prefix):
            return _check_code_token(token[len(prefix) :], "js"), ""
    if token in ("-r", "--require") or token.startswith("--require=") or (token.startswith("-r") and len(token) > 2):
        return (
            _deny(
                "node -r/--require 会预载任意脚本、可能拆掉删除防护，已拒绝执行",
                f"node require token={token!r}",
            ),
            "",
        )
    return None, ""


def _deny(reason: str, detail: str = "") -> SandboxVerdict:
    return SandboxVerdict(ok=False, reason=reason, detail=detail)


def _within(root: Path, target: Path) -> bool:
    """``target`` 是否等于 ``root`` 或落在其下（Windows 上大小写不敏感）。"""
    return target == root or root in target.parents


def _has_parent_segment(token: str) -> bool:
    return any(part == ".." for part in re.split(r"[\\/]+", token))


def _absolute_kind(token: str) -> str:
    """绝对路径分类：``unc`` / ``drive`` / ``drive_relative`` / ``posix`` / ``""``。"""
    if token.startswith("\\\\") or token.startswith("//"):
        return "unc"
    if _DRIVE_ABSOLUTE_RE.match(token):
        return "drive"
    if _DRIVE_RELATIVE_RE.match(token):
        return "drive_relative"
    if token == "/" or _POSIX_ABSOLUTE_RE.match(token):  # noqa: S105 - token 是命令 token，不是口令
        return "posix"
    first = token[1:].split("/", 1)[0].split("\\", 1)[0].lower() if token.startswith("/") else ""
    if first in _POSIX_ROOTS:
        return "posix"
    return ""


def _looks_like_path(token: str) -> bool:
    """保守判断一个 token 是否是要落到文件系统上的路径参数。

    代码片段（``print(1)``）、URL、开关（``-q``）不在这里解析；
    ``..`` / 绝对路径的 token 即使含特殊字符也会在别处被显式检查。
    ``/x`` 开头的 token 不是开关——POSIX 里那就是绝对路径，交给规则 1。
    """
    if not token or token.startswith("-"):
        return False
    return not any(ch in _NON_PATH_CHARS for ch in token)


def _path_parts(token: str) -> list[str]:
    """从 token 里挑出需要做包含性检查的路径片段。

    ``--git-dir=C:\\outside`` 这种「选项=绝对路径」也要查，所以按 ``=`` 拆开
    只检查右侧；代码片段（含括号/引号/$ 等）整段跳过——解释器内部的访问
    不在静态检查范围内（见模块 docstring）。
    """
    parts: list[str] = []
    if _absolute_kind(token) or _looks_like_path(token):
        parts.append(token)
    if "=" in token:
        for part in token.split("=")[1:]:
            if part and (_absolute_kind(part) or _has_parent_segment(part)):
                parts.append(part)
    return parts


def _check_env(token: str) -> SandboxVerdict | None:
    """规则 4：环境变量展开与 tilde——展开发生在沙箱之外，静态检查无法知道指向。"""
    if token.startswith("~"):
        return _deny(
            f"命令含 tilde 展开 {token!r}（等价于 $HOME 环境变量展开），无法确认它指向哪里，已拒绝执行",
            f"tilde token={token!r}",
        )
    if _ENV_PERCENT_RE.search(token) or _ENV_DOLLAR_RE.search(token):
        return _deny(
            f"命令含环境变量展开 {token!r}，无法确认它指向哪里，已拒绝执行",
            f"env-expansion token={token!r}",
        )
    return None


def _check_path_token(token: str, base: Path, root: Path, *, redirect: bool = False) -> SandboxVerdict | None:
    """检查单个路径 token 是否仍落在 workspace 内（规则 1–3、5）。"""
    kind = _absolute_kind(token)
    if kind == "unc":
        return _deny(
            f"UNC 路径 {token!r} 不在 workspace 内，已拒绝执行",
            f"unc token={token!r}",
        )
    if kind == "drive_relative":
        return _deny(
            f"盘符相对路径 {token!r} 无法确认落在 workspace 内，已拒绝执行",
            f"drive-relative token={token!r}",
        )
    try:
        target = Path(token).resolve() if kind in ("drive", "posix") else (base / token).resolve()
    except (OSError, ValueError) as exc:
        return _deny(
            f"命令里的路径 {token!r} 无法解析，已拒绝执行",
            f"{type(exc).__name__}: {exc}; token={token!r}",
        )
    if _within(root, target):
        return None
    if redirect:
        reason = f"重定向目标 {token!r} 不在 workspace 内，已拒绝执行"
    elif kind in ("drive", "posix"):
        reason = f"绝对路径 {token!r} 不在 workspace 内，已拒绝执行"
    elif _has_parent_segment(token):
        reason = f"父目录逃逸 {token!r} 落到 workspace 之外，已拒绝执行"
    else:
        reason = f"路径 {token!r} 解析后落在 workspace 之外，已拒绝执行"
    return _deny(reason, f"resolved={target}; token={token!r}")


def _executable_name(token: str) -> str:
    """白名单比对用的规范化命令名：剥路径与可执行后缀，小写。"""
    raw = token.strip()
    name = PureWindowsPath(raw).name.lower()
    for suffix in _EXE_SUFFIXES:
        if name.endswith(suffix):
            name = name[: -len(suffix)]
            break
    return name.strip()


def _check_executable(token: str, base: Path, root: Path) -> SandboxVerdict | None:
    """规则 7：只放行白名单里的解释器/内建命令。"""
    raw = token.strip()
    name = _executable_name(token)
    if not name:
        return _deny("命令为空：cmd 必须是非空字符串", "empty executable token")
    if name not in ALLOWED_BINARIES:
        allowed = ", ".join(sorted(ALLOWED_BINARIES))
        return _deny(
            f"命令 {name!r} 不在沙箱白名单内（允许：{allowed}），已拒绝执行",
            f"executable={raw!r}; allowed={sorted(ALLOWED_BINARIES)}",
        )
    kind = _absolute_kind(raw)
    if kind == "unc":
        return _deny(
            f"解释器路径 {raw!r} 是 UNC 路径，已拒绝执行",
            f"unc executable={raw!r}",
        )
    if kind == "drive_relative":
        return _deny(
            f"解释器路径 {raw!r} 是盘符相对路径，已拒绝执行",
            f"drive-relative executable={raw!r}",
        )
    if kind in ("drive", "posix"):
        # 解释器允许用绝对路径调用（Windows 上 `sys.executable` 就是绝对路径，
        # 现网与单测都靠它）。只要求名字在白名单里，见模块 docstring 的边界说明。
        return None
    if "\\" in raw or "/" in raw:
        try:
            target = (base / raw).resolve()
        except (OSError, ValueError) as exc:
            return _deny(
                f"解释器路径 {raw!r} 无法解析，已拒绝执行",
                f"{type(exc).__name__}: {exc}",
            )
        if not _within(root, target):
            return _deny(
                f"解释器路径 {raw!r} 不在 workspace 内，已拒绝执行",
                f"resolved={target}",
            )
    return None


def _check_code_token(code: str, lang: str) -> SandboxVerdict | None:
    """规则 8a：解释器代码参数里的删除原语（通道收口——删除必须经 fs.delete）。

    python 走 AST（别名调用/动态构造由子进程审计钩子兜底，见 ``ensure_guard_files``）；
    JS 无标准审计面，按保守 token 扫描——宁多拒。拒绝消息指明正道。
    """
    if lang == "py":
        try:
            tree = ast.parse(code, mode="exec")
        except SyntaxError as exc:
            return _deny(
                f"解释器代码参数无法解析（{exc.msg}），删除域检查宁可多拒，已拒绝执行",
                f"code={code!r}",
            )
        for node in ast.walk(tree):
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and node.func.attr in _PY_DELETE_ATTRS
            ):
                return _deny(
                    f"解释器代码参数含删除操作（.{node.func.attr}），删除必须经 fs.delete 工具，已拒绝执行",
                    f"code={code!r}",
                )
        return None
    for primitive in _JS_DELETE_PRIMITIVES:
        if primitive in code:
            return _deny(
                f"解释器代码参数含删除操作（{primitive}），删除必须经 fs.delete 工具，已拒绝执行",
                f"code={code!r}",
            )
    return None


class _BackslashOutsideQuotesError(ValueError):
    """引号外出现反斜杠：POSIX bash 里它是转义符，静态检查不可靠解析（D-037）。"""


class _CommandSubstitutionError(ValueError):
    """引号外出现反引号 / 未引号的左括号：命令替换，白名单挡不住（RVW-01）。"""


def _tokenize(cmd: str) -> list[str]:  # noqa: C901 - 预存复杂度热点（架构审计 §3 P1-1 God Object），待专项重构；门禁仍拦截新增热点
    """把命令行切成 token，保留重定向操作符，丢弃引号。

    POSIX bash 的最小够用切分：空白、换行、``;``、``|``、``&``、``<``、``>``
    在引号外是分隔符；``^`` 是普通字面量；**引号外的反斜杠是转义符**——
    静态检查无法可靠解析 ``\\..\\`` 这类拼写，直接拒绝（宁多拒，D-037）；
    引号内的反斜杠是字面量，原样保留。
    未闭合的引号一直吃到行尾——看不懂的形态交给后面的保守检查。
    """
    tokens: list[str] = []
    buf: list[str] = []
    quote: str | None = None
    i = 0
    length = len(cmd)
    while i < length:
        ch = cmd[i]
        if quote is not None:
            if ch == quote:
                quote = None
            elif quote == '"' and ch == "`":
                raise _CommandSubstitutionError(
                    f"backtick command substitution inside double quotes at {i}: {cmd[max(0, i - 12) : i + 12]!r}"
                )
            elif quote == '"' and ch == "\\" and i + 1 < length and cmd[i + 1] in ('"', "\\", "$", "`"):
                buf.append(cmd[i + 1])
                i += 2
                continue
            else:
                buf.append(ch)
            i += 1
            continue
        if ch == "\\":
            raise _BackslashOutsideQuotesError(f"backslash outside quotes at {i}: {cmd[max(0, i - 12) : i + 12]!r}")
        if ch in "`(":
            # 反引号与未引号的 `(` 都是命令替换/子 shell 语法：白名单只检查第一个
            # token，替换体里的 id/whoami/curl 会绕过它（RVW-01）。引号内的 ( 已在
            # 上面的 quote 分支消费，所以 `python -c "print(1)"` 不受影响。
            raise _CommandSubstitutionError(f"command substitution at {i}: {cmd[max(0, i - 12) : i + 12]!r}")
        if ch in "\"'":
            quote = ch
            i += 1
            continue
        if ch in "\r\n":
            # 换行在 bash 里同样是命令分隔符
            if buf:
                tokens.append("".join(buf))
                buf = []
            tokens.append(";")
            i += 1
            continue
        if ch.isspace():
            if buf:
                tokens.append("".join(buf))
                buf = []
            i += 1
            continue
        if ch in ";|&":
            if buf:
                tokens.append("".join(buf))
                buf = []
            tokens.append(ch)
            i += 1
            continue
        if ch in "<>":
            operator = ch
            if ch == ">" and i + 1 < length and cmd[i + 1] == ">":
                operator = ">>"
                i += 1
            if buf and "".join(buf).isdigit():
                # `2>` / `2>>`：fd 号属于操作符
                operator = "".join(buf) + operator
                buf = []
            elif buf:
                tokens.append("".join(buf))
                buf = []
            tokens.append(operator)
            i += 1
            continue
        buf.append(ch)
        i += 1
    if buf:
        tokens.append("".join(buf))
    return tokens


def command_uses_node(cmd: str) -> bool:
    """命令是否（任一段）直接调用 ``node``——NODE_OPTIONS 守卫的注入条件（D-084）。

    实测（2026-11-28）：NODE_OPTIONS 一旦存在，Windows 的 npm.cmd 报
    "Could not determine Node.js install directory"，npx shim 路径静默 exit 1——
    守卫只跟 node 直接调用走，包管理器的子进程树不注入。看不懂的命令
    （反斜杠/命令替换）返回 False：它们本来就过不了 ``check_command``。
    """
    try:
        tokens = _tokenize(cmd)
    except (_BackslashOutsideQuotesError, _CommandSubstitutionError):
        return False
    first = True
    for token in tokens:
        if token in (";", "|", "&"):
            first = True
            continue
        if first:
            if _executable_name(token) == "node":
                return True
            first = False
    return False


def check_command(cmd: str, workspace: Path, *, cwd: Path | None = None) -> SandboxVerdict:  # noqa: C901 - 预存复杂度热点（架构审计 §3 P1-1 God Object），待专项重构；门禁仍拦截新增热点
    """检查一条准备交给 ``shell.exec`` 的命令体。

    :param cmd: 用户/计划给出的命令行文本。
    :param workspace: workspace 根目录；所有路径解析后必须落在它下面。
    :param cwd: 命令实际的工作目录（默认 workspace）。相对路径按它解析，
        这样 ``cwd`` 在子目录时 ``..`` 回到 workspace 根仍然合法。
    :return: ``SandboxVerdict``；``ok`` 为假时 registry 必须拒绝执行。

    纯函数：不启动进程、不写盘、不读环境变量、不碰全局状态。
    """
    if not isinstance(cmd, str) or not cmd.strip():
        return _deny("命令为空：cmd 必须是非空字符串", "empty command")
    try:
        root = Path(workspace).resolve()
    except (OSError, ValueError) as exc:
        return _deny("workspace 无法解析，已拒绝执行", f"{type(exc).__name__}: {exc}")
    base = root if cwd is None else Path(cwd)
    try:
        base = base.resolve()
    except (OSError, ValueError) as exc:
        return _deny("命令的工作目录无法解析，已拒绝执行", f"{type(exc).__name__}: {exc}")
    if not _within(root, base):
        return _deny(
            f"命令的工作目录 {str(cwd)!r} 不在 workspace 内，已拒绝执行",
            f"cwd={base}",
        )

    try:
        tokens = _tokenize(cmd)
    except _BackslashOutsideQuotesError as exc:
        return _deny(
            "命令在引号外含反斜杠：POSIX bash 里它是转义符，静态检查无法可靠解析，已拒绝执行",
            f"{exc}",
        )
    except _CommandSubstitutionError as exc:
        return _deny(
            "命令含反引号或未引号的括号（环境变量/命令替换/子 shell），白名单无法约束替换体，已拒绝执行",
            f"{exc}",
        )
    exec_pending = True
    saw_exec = False
    redirect_target = False
    fd_dup = False
    current_exec = ""
    code_lang = ""
    git_clean_armed = False
    git_clean_dryrun = False
    for token in tokens:
        if fd_dup:
            fd_dup = False
            if token.isdigit() or token == "-":  # noqa: S105 - token 是命令 token，不是口令
                continue
            redirect_target = True
        if token == "&" and redirect_target:  # noqa: S105 - token 是命令 token，不是口令
            # 重定向目标写成 `&1` / `&2`：文件描述符复制，不是路径
            fd_dup = True
            redirect_target = False
            continue
        if token in _SEPARATORS:
            if git_clean_armed and not git_clean_dryrun:
                return _deny(
                    "git clean 会删除文件（仅 -n/--dry-run 允许），删除必须经 fs.delete 工具，已拒绝执行",
                    "git clean segment ended without dry-run",
                )
            exec_pending = True
            redirect_target = False
            current_exec = ""
            code_lang = ""
            git_clean_armed = False
            git_clean_dryrun = False
            continue
        if _REDIRECT_RE.match(token):
            redirect_target = True
            continue
        verdict = _check_env(token)
        if verdict is not None:
            return verdict
        if exec_pending:
            verdict = _check_executable(token, base, root)
            if verdict is not None:
                return verdict
            current_exec = _executable_name(token)
            exec_pending = False
            saw_exec = True
            redirect_target = False
            continue
        if redirect_target:
            redirect_target = False
            if token.startswith("&"):
                continue
            verdict = _check_path_token(token, base, root, redirect=True)
            if verdict is not None:
                return verdict
            continue
        if code_lang:
            # 规则 8a：上一 token 是代码参数位（-c / -e / --eval），这一 token 是代码。
            verdict = _check_code_token(token, code_lang)
            if verdict is not None:
                return verdict
            code_lang = ""
            continue
        if current_exec in ("python", "node"):
            verdict, next_lang = _check_interpreter_token(current_exec, token)
            if verdict is not None:
                return verdict
            if next_lang:
                code_lang = next_lang
                continue
        if current_exec == "npm" and any(primitive in token for primitive in _JS_DELETE_PRIMITIVES):
            return _deny(
                f"npm 参数含删除操作（{token!r}），删除必须经 fs.delete 工具，已拒绝执行",
                f"npm token={token!r}",
            )
        if current_exec == "git" and token == "clean":  # noqa: S105 - token 是命令 token，不是口令
            # 规则 8c：git clean 会删文件——只放行纯 dry-run 形态（-n/--dry-run）。
            git_clean_armed = True
            continue
        if git_clean_armed and current_exec == "git":
            if token in _SAFE_CLEAN_FLAGS:
                if token in ("-n", "--dry-run"):
                    git_clean_dryrun = True
                continue
            if token.startswith("-") and "f" in token.lower():
                return _deny(
                    "git clean 带 force 会删除文件（仅 -n/--dry-run 允许），删除必须经 fs.delete 工具，已拒绝执行",
                    f"git clean token={token!r}",
                )
            # 非旗标 token（路径等）暂不拦：没有 force 就删不了，段尾统一收紧。
        if _looks_like_path(token) or _absolute_kind(token) or "=" in token:
            for part in _path_parts(token):
                verdict = _check_path_token(part, base, root)
                if verdict is not None:
                    return verdict
    if git_clean_armed and not git_clean_dryrun:
        return _deny(
            "git clean 会删除文件（仅 -n/--dry-run 允许），删除必须经 fs.delete 工具，已拒绝执行",
            "git clean segment ended without dry-run",
        )
    if not saw_exec:
        return _deny("命令为空：cmd 必须是非空字符串", f"no executable token in {cmd!r}")
    return _OK


def _path_key(env: dict[str, str]) -> str:
    """`PATH` 在 Windows 上可能叫 `Path`：环境变量名大小写不敏感，键名却不是。"""
    for key in env:
        if key.upper() == "PATH":
            return key
    return "PATH"


def _prepend_service_interpreter(env: dict[str, str]) -> None:
    """把「跑服务的这个解释器」放到子进程 PATH 的最前面。

    没有这一步，`python -m pytest` 用的是 PATH 上碰巧排第一的那个 python——
    和跑服务的解释器不是同一个，于是 `python -m jagent.api` 起服务后
    「跑回归测试」必然 `No module named pytest`（本机就是这样红的）。

    白名单又不允许绝对路径，用户没有别的办法指定解释器；所以「命令里的 python
    就是跑 JAgent 的这个 python」是这里唯一自洽的语义。

    **不做 resolve()**（D-038 容器验证发现）：Linux 的 uv/venv python 是指向
    真实解释器的符号链接，resolve 会把 exe_dir 解析到系统 python 目录——前置
    失效，`python -m pytest` 落到系统解释器（No module named pytest）。按
    未解析的字符串去重即可，两平台语义一致。
    """
    exe_dir = Path(sys.executable).parent
    key = _path_key(env)
    parts = [part for part in env.get(key, "").split(os.pathsep) if part]
    rest = [part for part in parts if Path(part) != exe_dir]
    env[key] = os.pathsep.join([str(exe_dir), *rest])


def _write_if_changed(path: Path, content: str) -> None:
    """内容没变就不重写——重复生成不制造假 mtime 变化。"""
    if path.is_file() and path.read_text(encoding="utf-8") == content:
        return
    path.write_text(content, encoding="utf-8")


_GUARD_PY_TEMPLATE = '''"""sandbox-guard · 审计钩子（PEP 578，D-054）——由 JAgent 沙箱生成，勿手改。

删除域边界执行（误操作级防护）：os.remove / os.rmdir / shutil.rmtree 在 C 层触发
审计事件，先于语言语义——getattr / exec / 动态构造同样被拦；钩子无卸载 API。
策略（分层）：
- 进程临时区（TEMP/TMP/TMPDIR + 系统临时目录）内放行——tempfile 验证可写性
  用"创建→删除"探测循环，拦了会瘫掉整个临时文件机制（pytest capture 等）；
  OS 临时区按契约是易失数据。
- workspace 内非保护目标放行（pytest 清理、npm ci 等合法操作不受影响）。
- workspace 外（临时区之外）与受保护目标一律拒。
残险：系统临时区内的删除放行（OS 临时区契约）；蓄意多步升级逃逸
（os.execv 换进程等）属"防恶意"域，归容器隔离（D-047）；
本文件本体可被解释器写篡改（同属 RT-08 写半边残留）。
"""
import os
import sys

_WS = __WS__
_RULES = __RULES__
_TEMP_REGIONS = __TEMP_REGIONS__


def _norm(text):
    return os.path.normcase(os.path.realpath(os.path.abspath(text))).replace(os.sep, "/")


def _in_temp_region(target):
    return any(
        target == region or target.startswith(region + "/")
        for region in _TEMP_REGIONS
        if region
    )


def _guard_hook(event, args):
    if event not in ("os.remove", "os.rmdir", "shutil.rmtree"):
        return
    try:
        target = _norm(str(args[0]))
    except Exception:
        return
    if _in_temp_region(target):
        return
    if target == _WS:
        raise RuntimeError("sandbox-guard: workspace 根目录不可删除——请改用 fs.delete 工具")
    if not target.startswith(_WS + "/"):
        raise RuntimeError("sandbox-guard: 删除目标在 workspace 之外（%s）——删除必须经 fs.delete 工具" % target)
    rel = os.path.relpath(target, _WS).replace(os.sep, "/")
    for pattern, reason in _RULES:
        if rel == pattern or rel.startswith(pattern + "/"):
            raise RuntimeError(
                "sandbox-guard: 删除目标受保护（%s：%s）——删除必须经 fs.delete 工具" % (rel, reason)
            )


sys.addaudithook(_guard_hook)
'''

_GUARD_JS_TEMPLATE = """// sandbox-guard · node 删除防护（D-054）——由 JAgent 沙箱生成，勿手改。
// 误操作级：monkey-patch fs 的删除原语（node 无审计钩子等价物）；
// 专家级绕过（process.binding 等）归容器隔离（D-047）。
const path = require('path');
const WS = __WS__;
const RULES = __RULES__;
const TEMP_REGIONS = __TEMP_REGIONS__;
const casefold = process.platform === 'win32';

function deny(target, why) {
  throw new Error('sandbox-guard: 删除被拒绝（' + why + '）——请改用 fs.delete 工具: ' + target);
}
function inTempRegion(abs) {
  const slashAbs = abs.replace(/\\\\/g, '/');
  const norm = casefold ? slashAbs.toLowerCase() : slashAbs;
  return TEMP_REGIONS.some(region => {
    if (!region) return false;
    const rn = casefold ? region.toLowerCase() : region;
    return norm === rn || norm.startsWith(rn + '/');
  });
}
function check(target) {
  const abs = path.resolve(String(target));
  if (inTempRegion(abs)) return;
  const slashAbs = abs.replace(/\\\\/g, '/');
  const norm = casefold ? slashAbs.toLowerCase() : slashAbs;
  const wn = casefold ? WS.toLowerCase() : WS;
  if (!(norm === wn || norm.startsWith(wn + '/'))) deny(abs, '目标在 workspace 之外');
  const rel = path.relative(WS, abs).split(path.sep).join('/');
  const reln = casefold ? rel.toLowerCase() : rel;
  for (const entry of RULES) {
    const pattern = casefold ? entry[0].toLowerCase() : entry[0];
    if (reln === pattern || reln.startsWith(pattern + '/')) deny(abs, entry[1]);
  }
}
const fs = require('fs');
// 回调版原语（unlink/rmdir）也要补：动态构造 fs[k](path, cb) 会挑没打补丁的名字。
for (const name of ['unlinkSync', 'rmSync', 'rmdirSync', 'unlink', 'rmdir', 'rm']) {
  const original = fs[name];
  if (typeof original !== 'function') continue;
  fs[name] = function (...callArgs) {
    if (callArgs.length > 0) check(callArgs[0]);
    return original.apply(this, callArgs);
  };
}
"""


def _norm_guard_path(text: str) -> str:
    """guard 生成期的路径归一化：与钩子运行时的 ``_norm`` 同一规则。

    realpath 跟随符号链接、normcase 做 win32 大小写折叠、分隔符统一成 posix。
    workspace 与 pattern 必须用同一套归一化，否则边界比较会因分隔符/大小写错位
    而失守（初版漏掉 workspace 的归一化，普通文件删除被误判为越界）。
    """
    return os.path.normcase(os.path.realpath(os.path.abspath(text))).replace(os.sep, "/")


def ensure_guard_files(
    workspace: Path,
    protect: Sequence[ProtectRule],
    temp_regions: Sequence[str] = (),
) -> Path:
    """生成子进程删除防护的 guard 文件，返回 guard 目录。

    ``sitecustomize.py``（python 向量）：解释器启动时装审计钩子——删除原语
    （os.remove/os.rmdir/shutil.rmtree）在 C 层按策略拒绝，动态构造同样覆盖；
    ``guard.js``（node 向量）：``NODE_OPTIONS --require`` 预载，monkey-patch
    fs 的删除原语（误操作级）。内容确定性：只在变化时重写。

    策略与 protect.toml（I6 旋钮）同源：workspace 外与受保护目标一律拒，
    workspace 内非保护目标放行；进程临时区（TEMP/TMP 原值 + 系统临时目录）
    放行——tempfile 的"创建→删除"探测循环属于运行时基建，拦了会瘫掉
    pytest capture 等机制。workspace 与 pattern 的归一化在生成时完成，
    与钩子运行时的 ``_norm`` 对齐。
    """
    root = Path(workspace).resolve()
    guard_dir = root / ".sandbox" / "guard"
    guard_dir.mkdir(parents=True, exist_ok=True)
    ws_norm = _norm_guard_path(str(root))
    rules = tuple(
        (
            os.path.normcase(rule.pattern).replace(os.sep, "/").strip("/"),
            rule.reason,
        )
        for rule in protect
    )
    regions = tuple(_norm_guard_path(region) for region in temp_regions if region)
    py_text = (
        _GUARD_PY_TEMPLATE.replace("__WS__", repr(ws_norm))
        .replace("__RULES__", repr(rules))
        .replace("__TEMP_REGIONS__", repr(regions))
    )
    js_text = (
        _GUARD_JS_TEMPLATE.replace("__WS__", json.dumps(ws_norm))
        .replace("__RULES__", json.dumps([list(rule) for rule in rules]))
        .replace("__TEMP_REGIONS__", json.dumps(list(regions)))
    )
    _write_if_changed(guard_dir / "sitecustomize.py", py_text)
    _write_if_changed(guard_dir / "guard.js", js_text)
    return guard_dir


def scrub_env(
    base: dict[str, str] | None = None,
    workspace: Path | None = None,
    protect: Sequence[ProtectRule] | None = None,
    node_guard: bool = True,
) -> dict[str, str]:
    """给子进程一份把 home/tmp 关进 workspace 的环境变量。

    ``HOME`` / ``USERPROFILE`` 指向 ``workspace/.sandbox/home``，
    ``TEMP`` / ``TMP`` 指向 ``workspace/.sandbox/tmp``，目录不存在时创建；
    其余变量（``PATH``、``SystemRoot`` 等）原样保留，否则子进程连解释器都找不到。
    ``PATH`` 会被重排：服务自己的解释器目录排在最前，见 ``_prepend_service_interpreter``。

    删除域的机制防护（D-054）：同时生成并注入子进程审计钩子——
    ``PYTHONPATH`` 指向 ``workspace/.sandbox/guard``（sitecustomize 装钩子，
    os.remove/os.rmdir/shutil.rmtree 在 C 层按策略拒绝），``NODE_OPTIONS``
    预载 ``guard.js``（node 无审计钩子，monkey-patch 为误操作级防护）。

    :param base: 起始环境变量，默认 ``os.environ``；不会被原地修改。
    :param workspace: 不传时只复制一份环境变量，不做任何改写/建目录。
    :param protect: 高危目标保护清单；缺省用 ``DEFAULT_PROTECT_RULES``。
    :param node_guard: 是否注入 ``NODE_OPTIONS`` 预载守卫（D-054 L5）。D-084 起
        由 shell 工具按命令首 token 分流（``command_uses_node``）：NODE_OPTIONS
        一旦存在，Windows npm/npx 全家失效，守卫只跟 node 直接调用走。
    """
    env = dict(os.environ if base is None else base)
    if workspace is None:
        return env
    rules = DEFAULT_PROTECT_RULES if protect is None else tuple(protect)
    sandbox = Path(workspace).resolve() / ".sandbox"
    home = sandbox / "home"
    tmp = sandbox / "tmp"
    home.mkdir(parents=True, exist_ok=True)
    tmp.mkdir(parents=True, exist_ok=True)
    # 进程临时区（钩子放行面，D-054）：改写前的原值（系统临时目录）+ workspace tmp。
    # 必须在 TEMP/TMP 被改写**之前**取原值——系统临时目录是 tempfile 候选探测链的
    # 一环，钩子拦了它会瘫掉子进程的临时文件机制（pytest capture 等）。
    temp_regions = [env[key] for key in ("TMPDIR", "TEMP", "TMP") if env.get(key)] + [str(tmp)]
    for key in [
        key for key in env if key.upper() in _SCRUBBED_KEYS or any(part in key.upper() for part in _SECRET_KEY_PARTS)
    ]:
        # Windows 的环境变量大小写不敏感，先清掉 `Home` 这类同义键再写。
        env.pop(key, None)
    env["HOME"] = str(home)
    env["USERPROFILE"] = str(home)
    env["TEMP"] = str(tmp)
    env["TMP"] = str(tmp)
    if sys.platform == "win32":
        # Git Bash（MSYS2）调用原生 exe 时会改写 POSIX 风格参数（/etc → Git 安装
        # 目录）：关掉改写，放行命令的参数不被静默变形（D-037）。
        env["MSYS2_ARG_CONV_EXCL"] = "*"
    _prepend_service_interpreter(env)
    # 删除域的机制防护：生成并注入审计钩子（python）与预载补丁（node），见 D-054。
    guard_dir = ensure_guard_files(workspace, rules, temp_regions)
    existing_pythonpath = env.get("PYTHONPATH")
    env["PYTHONPATH"] = str(guard_dir) + (os.pathsep + existing_pythonpath if existing_pythonpath else "")
    # NODE_OPTIONS 的解析会吃掉反斜杠（\U 变 U）：guard 路径一律用正斜杠。
    guard_js = str(guard_dir / "guard.js").replace(os.sep, "/")
    existing_node_options = env.get("NODE_OPTIONS")
    if node_guard:
        env["NODE_OPTIONS"] = f'--require "{guard_js}"' + (f" {existing_node_options}" if existing_node_options else "")
    else:
        # D-084：NODE_OPTIONS 存在时 Windows npm/npx 全家失效（npm.cmd 报
        # "Could not determine Node.js install directory"；npx shim 路径静默
        # exit 1）——守卫只跟 node 直接调用走（command_uses_node），包管理器
        # 的子进程树不注入。npm-run 脚本路径无预载防护，登记为已知边界。
        env.pop("NODE_OPTIONS", None)
    return env


__all__ = [
    "ALLOWED_BINARIES",
    "SandboxVerdict",
    "check_command",
    "ensure_guard_files",
    "is_absolute_spelling",
    "scrub_env",
]
