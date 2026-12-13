"""JAgent v8 · 配置加载（宪法 I6 / brief §5.5）。

prompt / budget 是数据，不是代码：启动时从**包内** ``jagent/config/`` 读入，
并对 ``config/**`` 算一个 sha256。缺文件、缺字段一律拒绝启动，
不回落代码里的内联默认值——"配置漏写却照样跑"会让 A/B 结果无法归因。

没有全局单例：``wiring.build_app`` 调一次 :func:`load_config`，把 ``Config`` 注入各组件。
路径按 ``__file__`` 解析，与进程 CWD 无关。
"""

from __future__ import annotations

import hashlib
import re
import subprocess
import tomllib
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any

from .contracts import Budget, McpServerConfig, PiiPattern, ProtectRule, RedactRules

#: 包内配置目录（``jagent/config``）。按 ``__file__`` 解析，**不按 CWD**。
CONFIG_ROOT = Path(__file__).resolve().parent / "config"

#: PES 的提示词内联在 `planning.py` / `summarize.py` 里（与代码同处、可被类型检查覆盖），
#: 因此不再要求磁盘上的 prompt 文件。留这个元组是给"将来要外置"留一个入口。
REQUIRED_PROMPTS: tuple[str, ...] = ()


class ConfigError(RuntimeError):
    """配置缺失或损坏：启动必须失败；不存在"用内联默认值继续跑"的分支。"""


#: 非 prompt 的必需配置文件；缺失即拒绝启动。
REQUIRED_FILES: tuple[str, ...] = ("protect.toml", "mcp.toml", "redact.toml")


@dataclass(frozen=True)
class Config:
    """一次启动读到的全部外部化旋钮。

    ``hash`` 覆盖 ``config/**``：改任何一个字节都会变。
    """

    root: Path
    prompts: dict[str, str]
    budget: Budget
    #: fs.delete 的高危目标保护清单（D-054）：命中即 protected_target，审批不能覆盖。
    protect: tuple[ProtectRule, ...]
    #: PII 保守白名单（M3 / PRD 铁律 10）：进真相前的观测脱敏规则。
    redact: RedactRules
    hash: str
    #: 规则快路径（H3）：命中原样直达一个能力，**不做依赖闭包**。
    #: 默认空 = 不启用；写在 `config/rules.toml` 里才生效。
    pes_rules: tuple[dict[str, Any], ...] = ()


def load_config(root: Path | None = None) -> Config:
    """读配置并算指纹；``root`` 只用于测试或替换整棵配置树。

    缺 ``budget.toml``、``protect.toml``、必需 prompt 或预算字段时抛 :class:`ConfigError`。
    """
    root = CONFIG_ROOT if root is None else Path(root).resolve()
    budget_path = root / "budget.toml"
    if not budget_path.is_file():
        raise ConfigError(f"缺少预算配置：{budget_path}")
    budget = _load_budget(budget_path)
    prompts = _load_prompts(root)
    missing = [name for name in REQUIRED_PROMPTS if name not in prompts]
    if missing:
        names = ", ".join(f"{name}.md" for name in missing)
        raise ConfigError(f"缺少 prompt 文件：{names}（目录 {root / 'prompts'}）")
    missing_files = [name for name in REQUIRED_FILES if not (root / name).is_file()]
    if missing_files:
        raise ConfigError(f"缺少必需配置：{', '.join(missing_files)}（目录 {root}）")
    protect = _load_protect(root / "protect.toml")
    redact = _load_redact(root / "redact.toml")
    rules = _load_rules(root / "rules.toml")
    return Config(
        root=root,
        prompts=prompts,
        budget=budget,
        protect=protect,
        redact=redact,
        pes_rules=rules,
        hash=_hash(root),
    )


def _load_rules(path: Path) -> tuple[dict[str, Any], ...]:
    """``rules.toml`` → 规则快路径。可选文件：缺省 = 不启用。

    每条规则形如 ``{when = "contains:列出", use = "fs.list", args = {...}}``；
    规则是**加速器**，命中才用，命不中照常走模型。

    fail-closed（R8）：字段/类型/``when`` 语法不对启动即拒——坏规则若留到请求期
    才炸（例如 ``args = "x"``），就是一次 500，而不是"这条规则不生效"。
    """
    if not path.is_file():
        return ()
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError) as exc:
        raise ConfigError(f"rules.toml 解析失败：{exc}") from exc
    raw_rules = data.get("rule", [])
    if not isinstance(raw_rules, list):
        raise ConfigError("rules.toml 的 [[rule]] 必须是数组")
    rules: list[dict[str, Any]] = []
    for index, item in enumerate(raw_rules):
        if not isinstance(item, dict):
            raise ConfigError(f"rules.toml 第 {index} 条规则必须是表")
        unknown = sorted(set(item) - {"when", "use", "args"})
        if unknown:
            raise ConfigError(f"rules.toml 第 {index} 条规则有未知字段：{unknown}")
        raw_when = item.get("when")
        use = item.get("use")
        if not isinstance(raw_when, str) or not raw_when.strip():
            raise ConfigError(f"rules.toml 第 {index} 条规则缺非空 when")
        kind, separator, needle = raw_when.strip().partition(":")
        needle = needle.strip()
        if kind != "contains" or not separator or not needle:
            raise ConfigError(f'rules.toml 第 {index} 条规则的 when 必须是 "contains:<非空文本>"，实际 {raw_when!r}')
        if not isinstance(use, str) or not use.strip():
            raise ConfigError(f"rules.toml 第 {index} 条规则缺非空 use")
        raw_args = item.get("args", {})
        if not isinstance(raw_args, dict):
            raise ConfigError(f"rules.toml 第 {index} 条规则的 args 必须是表")
        # 存 canonical 形式：冒号后的空白归一，配置校验与匹配用同一个 needle。
        rules.append({"when": f"{kind}:{needle}", "use": use.strip(), "args": dict(raw_args)})
    return tuple(rules)


def _load_budget(path: Path) -> Budget:
    try:
        with path.open("rb") as handle:
            data = tomllib.load(handle)
    except (OSError, tomllib.TOMLDecodeError) as exc:
        raise ConfigError(f"无法读取预算配置 {path}：{exc}") from exc
    try:
        return Budget.from_mapping(data)
    except (TypeError, ValueError) as exc:
        raise ConfigError(f"预算配置 {path} 非法：{exc}") from exc


def _load_protect(path: Path) -> tuple[ProtectRule, ...]:
    """``protect.toml`` → 高危目标保护规则（D-054）。fail-closed：schema 不对、
    缺字段、未知字段、空清单都拒绝启动——漏写一条保护规则不该静默缩边界。"""
    try:
        with path.open("rb") as handle:
            data = tomllib.load(handle)
    except (OSError, tomllib.TOMLDecodeError) as exc:
        raise ConfigError(f"无法读取高危清单 {path}：{exc}") from exc
    if data.get("schema") != "fs.protect.v1":
        raise ConfigError(f'高危清单 {path} 的 schema 非法：期望 "fs.protect.v1"，实际 {data.get("schema")!r}')
    targets = data.get("target")
    if not isinstance(targets, list) or not targets:
        raise ConfigError(f"高危清单 {path} 缺 [[target]] 规则（至少一条）")
    rules: list[ProtectRule] = []
    for index, item in enumerate(targets):
        if not isinstance(item, dict):
            raise ConfigError(f"高危清单 {path} 第 {index} 条规则必须是表")
        unknown = sorted(set(item) - {"pattern", "reason"})
        if unknown:
            raise ConfigError(f"高危清单 {path} 第 {index} 条规则有未知字段：{unknown}")
        pattern = item.get("pattern")
        reason = item.get("reason")
        if not isinstance(pattern, str) or not pattern.strip():
            raise ConfigError(f"高危清单 {path} 第 {index} 条规则缺非空 pattern")
        if not isinstance(reason, str) or not reason.strip():
            raise ConfigError(f"高危清单 {path} 第 {index} 条规则缺非空 reason")
        rules.append(ProtectRule(pattern=pattern.strip().strip("/"), reason=reason.strip()))
    return tuple(rules)


def _load_mcp(path: Path) -> tuple[McpServerConfig, ...]:
    """``mcp.toml`` → MCP 服务清单（D-082）。fail-closed：schema 不对、缺字段、
    未知字段、服务名重复都拒绝启动。空 ``[[server]]`` 清单合法 = MCP 关闭。
    服务名是工具名前缀（``<name>.<raw_tool>``），重名即工具名冲突。"""
    try:
        with path.open("rb") as handle:
            data = tomllib.load(handle)
    except (OSError, tomllib.TOMLDecodeError) as exc:
        raise ConfigError(f"无法读取 MCP 服务清单 {path}：{exc}") from exc
    if data.get("schema") != "mcp.servers.v1":
        raise ConfigError(f'MCP 服务清单 {path} 的 schema 非法：期望 "mcp.servers.v1"，实际 {data.get("schema")!r}')
    entries = data.get("server", [])
    if not isinstance(entries, list):
        raise ConfigError(f"MCP 服务清单 {path} 的 [[server]] 必须是表数组")
    servers: list[McpServerConfig] = []
    seen: set[str] = set()
    for index, item in enumerate(entries):
        if not isinstance(item, dict):
            raise ConfigError(f"MCP 服务清单 {path} 第 {index} 条服务必须是表")
        unknown = sorted(set(item) - {"name", "url"})
        if unknown:
            raise ConfigError(f"MCP 服务清单 {path} 第 {index} 条服务有未知字段：{unknown}")
        name = item.get("name")
        url = item.get("url")
        if not isinstance(name, str) or not name.strip():
            raise ConfigError(f"MCP 服务清单 {path} 第 {index} 条服务缺非空 name")
        if not isinstance(url, str) or not url.strip():
            raise ConfigError(f"MCP 服务清单 {path} 第 {index} 条服务缺非空 url")
        if name in seen:
            raise ConfigError(f"MCP 服务清单 {path} 服务名重复：{name}")
        seen.add(name)
        servers.append(McpServerConfig(name=name.strip(), url=url.strip()))
    return tuple(servers)


def load_mcp_servers(root: Path | None = None) -> tuple[McpServerConfig, ...]:
    """读 MCP 服务清单；``root`` 是 config 目录，缺省为包内 ``config/``（不按 CWD）。

    文件缺失由 :data:`REQUIRED_FILES` 在 :func:`load_config` 拦下；这里只管解析。
    """
    root = CONFIG_ROOT if root is None else Path(root).resolve()
    return _load_mcp(root / "mcp.toml")


def _load_redact(path: Path) -> RedactRules:
    """``redact.toml`` → PII 保守白名单（M3）。fail-closed：schema 不对、缺字段、
    未知字段、正则编不过、模式名重复都拒绝启动。空 ``[pii]`` 清单合法 =
    "PII 识别显式关闭"（与 mcp.toml 空清单同族，不是缺配置）。"""
    try:
        with path.open("rb") as handle:
            data = tomllib.load(handle)
    except (OSError, tomllib.TOMLDecodeError) as exc:
        raise ConfigError(f"无法读取脱敏规则 {path}：{exc}") from exc
    if data.get("schema") != "redact.rules.v1":
        raise ConfigError(f'脱敏规则 {path} 的 schema 非法：期望 "redact.rules.v1"，实际 {data.get("schema")!r}')
    pii = data.get("pii", {})
    if not isinstance(pii, dict):
        raise ConfigError(f"脱敏规则 {path} 的 [pii] 必须是表")
    unknown_top = sorted(set(pii) - {"fields", "pattern"})
    if unknown_top:
        raise ConfigError(f"脱敏规则 {path} 的 [pii] 有未知字段：{unknown_top}")
    return RedactRules(
        pii_patterns=_load_redact_patterns(path, pii.get("pattern", [])),
        pii_fields=_load_redact_fields(path, pii.get("fields", [])),
    )


def _load_redact_fields(path: Path, raw_fields: object) -> frozenset[str]:
    """``pii.fields`` → 小写字段名集合：每项必须是非空字符串（精确匹配白名单）。"""
    if not isinstance(raw_fields, list):
        raise ConfigError(f"脱敏规则 {path} 的 pii.fields 必须是字符串数组")
    fields: set[str] = set()
    for index, name in enumerate(raw_fields):
        if not isinstance(name, str) or not name.strip():
            raise ConfigError(f"脱敏规则 {path} 的 pii.fields 第 {index} 项必须是非空字段名")
        fields.add(name.strip().lower())
    return frozenset(fields)


def _load_redact_patterns(path: Path, raw_patterns: object) -> tuple[PiiPattern, ...]:
    """``[[pii.pattern]]`` → 编译后的模式表；正则在这里编（坏正则启动即拒）。"""
    if not isinstance(raw_patterns, list):
        raise ConfigError(f"脱敏规则 {path} 的 [[pii.pattern]] 必须是表数组")
    patterns: list[PiiPattern] = []
    seen: set[str] = set()
    for index, item in enumerate(raw_patterns):
        if not isinstance(item, dict):
            raise ConfigError(f"脱敏规则 {path} 的第 {index} 条模式必须是表")
        unknown = sorted(set(item) - {"name", "regex"})
        if unknown:
            raise ConfigError(f"脱敏规则 {path} 的第 {index} 条模式有未知字段：{unknown}")
        name = item.get("name")
        regex = item.get("regex")
        if not isinstance(name, str) or not name.strip():
            raise ConfigError(f"脱敏规则 {path} 的第 {index} 条模式缺非空 name")
        if not isinstance(regex, str) or not regex.strip():
            raise ConfigError(f"脱敏规则 {path} 的第 {index} 条模式缺非空 regex")
        if name.strip() in seen:
            raise ConfigError(f"脱敏规则 {path} 模式名重复：{name.strip()!r}（审计溯源要求一一对应）")
        seen.add(name.strip())
        try:
            compiled = re.compile(regex)
        except re.error as exc:
            raise ConfigError(f"脱敏规则 {path} 的模式 {name.strip()!r} 正则编不过：{exc}") from exc
        patterns.append(PiiPattern(name=name.strip(), regex=compiled))
    return tuple(patterns)


def _load_prompts(root: Path) -> dict[str, str]:
    """``prompts/*.md`` → ``{文件名去后缀: 内容}``；内容原样读入，不做模板解释。"""
    directory = root / "prompts"
    if not directory.is_dir():
        return {}
    try:
        return {path.stem: path.read_text(encoding="utf-8") for path in sorted(directory.glob("*.md"))}
    except OSError as exc:
        raise ConfigError(f"无法读取 prompt 目录 {directory}：{exc}") from exc


_JUNK_PARTS = (".DS_Store", "Thumbs.db", "__pycache__")
_JUNK_SUFFIXES = (".swp", ".tmp")


def _config_files(root: Path) -> list[tuple[str, Path]]:
    """``config/**`` 的确定性文件枚举，过滤 OS/编辑器垃圾（RVW-42）。

    `_hash` 与 `config_manifest` 必须共用它，否则「指纹覆盖面」与「清单」会分叉。
    """

    package = root.parent

    def keep(path: Path) -> bool:
        return (
            path.is_file()
            and path.name not in _JUNK_PARTS
            and not path.name.startswith(".")
            and not path.name.endswith(_JUNK_SUFFIXES)
            and "__pycache__" not in path.parts
        )

    entries = [(path.relative_to(package).as_posix(), path) for path in sorted(root.rglob("*")) if keep(path)]
    return sorted(entries)


def _hash(root: Path) -> str:
    """sha256 over 排序后的 ``(相对路径, 字节)``：``config/**``。

    相对路径一律相对包目录（``config/`` 的父目录），所以同一份配置换机器/换工作区
    仍得到同一个 hash；绝对路径不参与。
    """
    entries = _config_files(root)
    digest = hashlib.sha256()
    for relative, path in entries:
        digest.update(relative.encode("utf-8"))
        digest.update(b"\0")
        digest.update(path.read_bytes())
        digest.update(b"\0")
    return digest.hexdigest()


def config_manifest(root: Path | None = None) -> dict[str, str]:
    """``config/**`` 的逐文件 sha256 清单（D-035）。

    与 :func:`_hash` 同一套文件枚举（相对包目录的 posix 路径为键），所以
    manifest 的键集合与 ``config_hash`` 的覆盖面一致——评估对照（compare）
    用两份 manifest 的差异把 config_hash 变化归因到具体文件。
    """
    root = CONFIG_ROOT if root is None else Path(root).resolve()
    entries = _config_files(root)
    return {relative: hashlib.sha256(path.read_bytes()).hexdigest() for relative, path in entries}


@lru_cache(maxsize=1)
def git_commit() -> str:
    """本次启动的代码指纹：``git rev-parse --short HEAD``（脏工作区加 ``+dirty``）。

    探一次就缓存：一次进程里所有 run 记的是同一个值，不会因为跑到一半提交而变化。
    拿不到 git（非仓库 / 没装 git / 命令失败）一律返回 ``"unknown"``，绝不抛错。
    """
    return _probe_git_commit()


def _probe_git_commit() -> str:
    repo = Path(__file__).resolve().parents[1]
    head = _git(repo, "rev-parse", "--short", "HEAD")
    if head is None or not head.strip():
        return "unknown"
    commit = head.strip()
    # 状态探不到时只报 commit，不假装干净也不假装脏。
    status = _git(repo, "status", "--porcelain")
    if status is not None and status.strip():
        return f"{commit}+dirty"
    return commit


def _git(repo: Path, *args: str) -> str | None:
    """在包目录跑一条只读 git 命令；失败返回 ``None``（调用方决定怎么降级）。"""
    try:
        completed = subprocess.run(  # noqa: S603 - 固定 git 可执行文件，args 由本模块构造
            ["git", *args],  # noqa: S607 - git 是约定的硬依赖，非用户输入
            cwd=repo,
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if completed.returncode != 0:
        return None
    return completed.stdout


def runtime_env(config: Config) -> dict[str, str]:
    """一次 run 的环境指纹：代码版本 + 配置 hash。只读已加载的 ``Config``，不重读文件。"""
    return {"git_commit": git_commit(), "config_hash": config.hash}
