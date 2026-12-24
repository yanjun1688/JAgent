"""PES 配置加载（I6）。

budget / protect / mcp / redact 是数据，不是代码：启动时从包内 `pes/config/` 读入，
并对 `config/**` 算一个 sha256。缺文件、缺字段一律拒绝启动，不回落内联默认值。

没有全局单例：`wiring.build_pes` 调一次 `load_config`，把 `Config` 注入各组件。
路径按 `__file__` 解析，与进程 CWD 无关。
"""

from __future__ import annotations

import hashlib
import re
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .contracts import Budget, McpServerConfig, PiiPattern, ProtectRule, RedactRules
from .prompts import PromptBundle, default_prompts, load_prompts
from .subagents.bounded.contracts import BoundedBudget
from .subagents.coderunner.contracts import TaskBudget

#: 包内配置目录（`pes/config`）。按 `__file__` 解析，**不按 CWD**。
CONFIG_ROOT = Path(__file__).resolve().parent / "config"


class ConfigError(RuntimeError):
    """配置缺失或损坏：启动必须失败；不存在"用内联默认值继续跑"的分支。"""


#: 非 prompt 的必需配置文件；缺失即拒绝启动。
REQUIRED_FILES: tuple[str, ...] = ("protect.toml", "mcp.toml", "redact.toml", "subagents.toml", "prompts.toml")


@dataclass(frozen=True)
class Config:
    """一次启动读到的全部外部化旋钮。

    ``hash`` 覆盖 ``config/**``：改任何一个字节都会变。
    """

    root: Path
    budget: Budget
    #: fs.delete 的高危目标保护清单（D-054）：命中即 protected_target，审批不能覆盖。
    protect: tuple[ProtectRule, ...]
    #: PII 保守白名单（M3 / PRD 铁律 10）：进真相前的观测脱敏规则。
    redact: RedactRules
    hash: str
    #: 规则快路径（H3）：命中原样直达一个能力，**不做依赖闭包**。
    #: 默认空 = 不启用；写在 `config/rules.toml` 里才生效。
    pes_rules: tuple[dict[str, Any], ...] = ()
    coderunner_budget: TaskBudget = field(default_factory=TaskBudget)
    bounded_budget: BoundedBudget = field(default_factory=BoundedBudget)
    prompts: PromptBundle = field(default_factory=default_prompts)


def load_config(root: Path | None = None) -> Config:
    """读配置并算指纹；``root`` 只用于测试或替换整棵配置树。

    缺 ``budget.toml``、``protect.toml``、必需 prompt 或预算字段时抛 :class:`ConfigError`。
    """
    root = CONFIG_ROOT if root is None else Path(root).resolve()
    budget_path = root / "budget.toml"
    if not budget_path.is_file():
        raise ConfigError(f"缺少预算配置：{budget_path}")
    budget = _load_budget(budget_path)
    missing_files = [name for name in REQUIRED_FILES if not (root / name).is_file()]
    if missing_files:
        raise ConfigError(f"缺少必需配置：{', '.join(missing_files)}（目录 {root}）")
    protect = _load_protect(root / "protect.toml")
    redact = _load_redact(root / "redact.toml")
    rules = _load_rules(root / "rules.toml")
    coderunner_budget, bounded_budget = _load_subagents(root / "subagents.toml")
    prompts = _load_prompts(root / "prompts.toml")
    return Config(
        root=root,
        budget=budget,
        protect=protect,
        redact=redact,
        pes_rules=rules,
        coderunner_budget=coderunner_budget,
        bounded_budget=bounded_budget,
        prompts=prompts,
        hash=_hash(root),
    )


def _load_prompts(path: Path) -> PromptBundle:
    try:
        return load_prompts(path)
    except (OSError, tomllib.TOMLDecodeError, ValueError) as exc:
        raise ConfigError(f"prompts.toml 解析失败：{exc}") from exc


def _load_subagents(path: Path) -> tuple[TaskBudget, BoundedBudget]:
    """``subagents.toml`` → CodeRunner 与 BoundedExplorer 的外部化预算（Fail-Closed）。"""
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError) as exc:
        raise ConfigError(f"subagents.toml 解析失败：{exc}") from exc
    if data.get("schema") != "subagents.budget.v1":
        raise ConfigError(f"subagents.toml schema 非法：{data.get('schema')!r}")
    cr_raw = data.get("coderunner")
    bd_raw = data.get("bounded")
    if not isinstance(cr_raw, dict) or not isinstance(bd_raw, dict):
        raise ConfigError("subagents.toml 必须包含 [coderunner] 与 [bounded] 表")
    try:
        return TaskBudget.from_dict(cr_raw), BoundedBudget.from_dict(bd_raw)
    except (ValueError, TypeError) as exc:
        raise ConfigError(f"subagents.toml 预算字段非法：{exc}") from exc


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


_JUNK_PARTS = (".DS_Store", "Thumbs.db", "__pycache__")
_JUNK_SUFFIXES = (".swp", ".tmp")


def _config_files(root: Path) -> list[tuple[str, Path]]:
    """`config/**` 的确定性文件枚举，过滤 OS/编辑器垃圾。"""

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
    """sha256 over 排序后的 `(相对路径, 字节)`：`config/**`。

    相对路径一律相对包目录（`config/` 的父目录），所以同一份配置换机器/换工作区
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
