"""JAgent · 用户可安装 Agent Skill（D-084）。

skill = ``<数据根>/skills/<name>/SKILL.md`` 文件夹（Agent Skills 生态标准形态，
如 find-skills 只有单个 SKILL.md）。本模块是 skill 的唯一事实源：

* **发现**：扫描 + frontmatter 极简解析（total：BOM/CRLF/缺闭合/非 UTF-8 全不抛穿，
  坏 skill 进 ``invalid`` 明细而非拒绝启动——用户运行期内容与 memory.md 同信任层级）；
* **指纹**：manifest_hash 只由有效 SKILL.md 字节决定（与注入口径一致）；
* **安装/移除**：包装生态 CLI ``npx skills add``（staging 临时目录 + argv 列表传参
  不经 shell），归置到 skills 根；重名拒绝，坏产物拒绝。

信任层级（I9 登记，见台账 D-084）：skill 正文是**用户显式安装的委托指令**，
不做"数据不是指令"围栏——它就是要被规划遵循的指令；防线在结构层：
安装动作显式、``shell.exec`` 恒 gated、每条命令人工审批。
"""

from __future__ import annotations

import hashlib
import os
import re
import shutil
import subprocess
import tempfile
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

#: skill 目录名 / 移除入参的唯一合法形状（防路径逃逸：``..``、分隔符、大小写陷阱全挡）。
NAME_RE = re.compile(r"^[a-z0-9_-]+$")

_SKILL_FILE = "SKILL.md"
_INSTALL_TIMEOUT_S = 300.0
_INSTALL_ARGS = ("npx", "-y", "skills@latest", "add", "{repo}", "--skill", "{skill}", "-y", "--copy")

#: frontmatter 折行值的续行判定：不是 ``key:`` 也不是闭合标记的行。
_KEY_RE = re.compile(r"^\s*[A-Za-z_-]+\s*:")
_DESCRIPTION_RE = re.compile(r"^\s*description\s*:\s*(.*)$")


class SkillError(RuntimeError):
    """skill 安装/移除失败（管理面操作，消息给人读）。"""


@dataclass(frozen=True)
class SkillInfo:
    """一个有效 skill：目录名是唯一权威（frontmatter 的 name 字段仅供参考）。"""

    name: str
    description: str
    path: Path


@dataclass(frozen=True)
class InvalidSkill:
    """一个无效 skill 及原因：不注入、不进指纹，但必须可见（API 展示）。"""

    name: str
    reason: str


@dataclass(frozen=True)
class SkillsScan:
    valid: tuple[SkillInfo, ...]
    invalid: tuple[InvalidSkill, ...]


#: 安装器的外部执行口（测试打桩用）；正常路径是 :func:`_run_npx`。
Runner = Callable[[list[str], Path], None]


def discover_skills(root: Path | None) -> SkillsScan:
    """扫描 skills 根：有 ``SKILL.md`` 的子目录 = skill；缺目录 = 合法零态。"""
    if root is None or not Path(root).is_dir():
        return SkillsScan((), ())
    valid: list[SkillInfo] = []
    invalid: list[InvalidSkill] = []
    for entry in sorted(Path(root).iterdir(), key=lambda p: p.name):
        if not entry.is_dir() or not (entry / _SKILL_FILE).is_file():
            continue
        name = entry.name
        if not NAME_RE.match(name):
            invalid.append(InvalidSkill(name=name, reason="目录名不合规（限小写字母/数字/下划线/连字符）"))
            continue
        text = _read_text(entry / _SKILL_FILE)
        if text is None:
            invalid.append(InvalidSkill(name=name, reason=f"{_SKILL_FILE} 不是可读 UTF-8 文本"))
            continue
        description = _frontmatter_description(text)
        if description is None:
            invalid.append(InvalidSkill(name=name, reason="frontmatter 缺非空 description"))
            continue
        valid.append(SkillInfo(name=name, description=description, path=entry / _SKILL_FILE))
    return SkillsScan(tuple(valid), tuple(invalid))


def manifest_hash(root: Path | None) -> str:
    """run.started.env 第三键：只由**有效** SKILL.md 字节决定（与注入口径一致）。

    排序后累入 (name, bytes)，同一份内容跨机器得到同一个 hash；空目录是稳定常量。
    """
    digest = hashlib.sha256()
    scan = discover_skills(root)
    for info in sorted(scan.valid, key=lambda s: s.name):
        digest.update(info.name.encode("utf-8"))
        digest.update(b"\0")
        digest.update(info.path.read_bytes())
        digest.update(b"\0")
    return digest.hexdigest()


def install_skill(root: Path, repo: str, skill: str, *, runner: Runner | None = None) -> SkillInfo:
    """包装 ``npx skills add``：staging 临时目录安装 → 归置到 skills 根。

    重名拒绝（不静默覆盖）；CLI 失败/产物缺 SKILL.md/装上但校验不过都报
    :class:`SkillError`，skills 根不留残留。argv 列表传参不经 shell。
    """
    _check_name(skill)
    repo_arg = _check_repo(repo)
    target = Path(root) / skill
    if target.exists():
        raise SkillError(f"skill {skill!r} 已存在（先移除再安装）")
    run = runner or _run_npx
    argv = ["npx", "-y", "skills@latest", "add", repo_arg, "--skill", skill, "-y", "--copy"]
    with tempfile.TemporaryDirectory(prefix="jagent-skills-") as staging:
        staging_path = Path(staging)
        run(argv, staging_path)
        src = staging_path / ".agents" / "skills" / skill
        if not (src / _SKILL_FILE).is_file():
            raise SkillError(f"安装产物缺 {_SKILL_FILE}：CLI 可能没有装上该 skill")
        Path(root).mkdir(parents=True, exist_ok=True)
        shutil.copytree(src, target)
    scan = discover_skills(Path(root))
    for info in scan.valid:
        if info.name == skill:
            return info
    reason = next((item.reason for item in scan.invalid if item.name == skill), "安装产物校验未通过")
    raise SkillError(f"安装完成但校验失败：{reason}")


def remove_skill(root: Path, name: str) -> None:
    """移除一个 skill 目录；名字严格校验（防 ``..`` 等路径逃逸）。"""
    _check_name(name)
    target = Path(root) / name
    if not target.is_dir():
        raise SkillError(f"skill {name!r} 不存在")
    shutil.rmtree(target)


def _run_npx(argv: list[str], cwd: Path) -> None:
    """真实执行口：定位 npx（Windows 走 cmd /c 包一层 .cmd shim），失败带 stderr 摘要。"""
    npx = shutil.which("npx")
    if npx is None:
        raise SkillError("未找到 npx：请安装 Node.js（含 npx）后重试")
    cmd = [npx, *argv[1:]]
    if os.name == "nt" and npx.lower().endswith((".cmd", ".bat")):
        cmd = ["cmd", "/c", *cmd]
    try:
        completed = subprocess.run(  # noqa: S603 - argv 由本模块构造，无用户 shell 拼接
            cmd,
            cwd=str(cwd),
            capture_output=True,
            text=True,
            timeout=_INSTALL_TIMEOUT_S,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise SkillError(f"安装超时（{_INSTALL_TIMEOUT_S:g}s）") from exc
    if completed.returncode != 0:
        tail = (completed.stderr or completed.stdout or "")[-800:].strip()
        raise SkillError(f"skills CLI 失败（exit {completed.returncode}）：{tail}")


def _check_name(name: str) -> None:
    if not NAME_RE.match(name):
        raise SkillError(f"skill 名只允许小写字母/数字/下划线/连字符：{name!r}")


def _check_repo(repo: str) -> str:
    repo_arg = repo.strip()
    if (
        not repo_arg
        or len(repo_arg) > 300
        or repo_arg.startswith("-")
        or any(ch.isspace() and ch != " " for ch in repo_arg)
    ):
        raise SkillError(f"repo 参数不合法：{repo!r}")
    if any(ord(ch) < 32 for ch in repo_arg):
        raise SkillError(f"repo 参数不合法：{repo!r}")
    return repo_arg


def _read_text(path: Path) -> str | None:
    """utf-8-sig 读文本（BOM 安全）；不可读/非文本返回 None（total，不抛穿）。"""
    try:
        return path.read_text(encoding="utf-8-sig")
    except (OSError, UnicodeDecodeError, ValueError):
        return None


def _frontmatter_description(text: str) -> str | None:
    """极简 frontmatter 解析：``---`` 块内的 ``description:`` 值（支持折行拼接）。

    缺闭合标记、缺 key、空值都返回 None；任何输入都不抛异常。
    """
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return None
    block: list[str] = []
    closed = False
    for line in lines[1:]:
        if line.strip() == "---":
            closed = True
            break
        block.append(line)
    if not closed:
        return None
    parts: list[str] = []
    for line in block:
        matched = _DESCRIPTION_RE.match(line)
        if matched:
            parts = [matched.group(1).strip()]
            continue
        if parts and line.strip() and not _KEY_RE.match(line):
            parts.append(line.strip())
        elif parts and not line.strip():
            break
    description = " ".join(part for part in parts if part).strip()
    return description or None
