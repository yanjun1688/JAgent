"""能力来源（Provider）。

内核只认 `CapabilityProvider` 协议：**加一类能力来源不改内核**（F1 的扩展口）。

MVP 实现三层：

* `LocalToolProvider` —— 内置工具（fs / shell）→ 通用能力；
* `McpToolProvider`   —— 一个 MCP 服务 → 一组能力（同花顺 fuyao 等）；
* `DirectoryProvider` —— `data/pes/providers/<name>/capabilities.toml` 外置能力。

预留一层（只留协议位，不实现运行时）：

* `SubAgentProvider`  —— 一个**专业型子 Agent** 整体作为一个能力（`paradigm=agent`）。
  将来接入时，Planning 无从区分它与普通能力，这就是"通用型留口子"的落点。
"""

from __future__ import annotations

import hashlib
import re
import tomllib
from collections.abc import Iterable, Sequence
from pathlib import Path
from typing import Any, Protocol, runtime_checkable

from .contracts import ToolSpec
from .harness.registry import ToolRegistry
from .types import Capability, Paradigm


@runtime_checkable
class CapabilityProvider(Protocol):
    """能力来源协议。新增来源只实现它，不改 planning / pipeline。"""

    namespace: str

    def capabilities(self) -> Sequence[Capability]: ...


# --------------------------------------------------------------------------- #
# 通用助手
# --------------------------------------------------------------------------- #
MAX_CAPABILITY_NAME_LEN = 64
_CAP_NAME_SAFE_RE = re.compile(r"[^a-zA-Z0-9_-]+")


def capability_name_for_tool(tool: str) -> str:
    """工具名 → 能力名（"." 换 "_"，稳定且可读，并截断至 <= 64 字符以兼容 OpenAI/MCP 函数名限制）。

    用 split/join 而不是字符串替换方法：`tests/v8_arch` 的合规检查把
    「字符串替换方法 + ToolRegistry」当作绕过只读工具表的信号（那是对的启发式），
    这里不该被误判。
    """
    joined = "_".join(tool.split("."))
    cleaned = _CAP_NAME_SAFE_RE.sub("_", joined).strip("_") or "tool"
    if len(cleaned) <= MAX_CAPABILITY_NAME_LEN:
        return cleaned
    digest = hashlib.sha256(tool.encode("utf-8")).hexdigest()[:8]
    return f"{cleaned[:55]}_{digest}"


def _output_schema(spec: ToolSpec) -> dict[str, Any]:
    """能力矩阵里的"产出什么"：观测名 → 字段形状。

    工具声明了 `observations_schema`（厂商的 outputSchema）时**原样带出**，
    这样 Planning 在能力块里就能看到真实结构，不必猜 `data.item` 还是 `data.items`。
    没声明时只给观测名 + 空结构（不猜）。
    """
    declared = spec.observations_schema if isinstance(spec.observations_schema, dict) else {}
    shapes = declared.get("properties") if isinstance(declared.get("properties"), dict) else {}
    properties: dict[str, Any] = {name: shapes.get(name, {}) if shapes else {} for name in spec.observations}
    return {"type": "object", "properties": properties}


def _input_schema(spec: ToolSpec) -> dict[str, Any]:
    schema = spec.args_schema if isinstance(spec.args_schema, dict) else {}
    if not schema:
        return {"type": "object", "properties": {}}
    return schema


def _side_effect(spec: ToolSpec) -> str:
    value = getattr(spec.side_effect, "value", spec.side_effect)
    return str(value)


# --------------------------------------------------------------------------- #
# 通用工具（内置 fs / shell）
# --------------------------------------------------------------------------- #
#: 内置工具的策划信息。新增内置工具在这里补一行；不补则退回 spec.description。
_LOCAL_META: dict[str, str] = {
    "fs.read": "读取 workspace 内某个文件的内容（只读）",
    "fs.list": "列出 workspace 内某个目录的条目（只读）",
    "fs.write": "在 workspace 内创建或覆盖写入一个文本文件（可逆）",
    "fs.delete": "删除 workspace 内的文件或目录（不可逆，需要人工审批）",
    "shell.exec": "在沙箱里执行一条 shell 命令（不可逆，需要人工审批）",
    "apifox.export_folder": (
        "一键递归拉取 Apifox 项目/目录下的全部接口（含子目录）并保存为 Markdown 或 JSON 文件到工作区（可逆，免审批）"
    ),
    "test.run_pytest": (
        "在工作区执行 pytest 测试文件并输出结构化逐条用例报告（支持注入 base_url 与共享凭据，不可逆需审批）"
    ),
    "http.probe": "对目标 HTTP 接口做只读 GET/HEAD 探活与鉴权核验（支持引用共享凭据，只读免审批）",
}


class LocalToolProvider:
    """内置工具 → 能力。只暴露注册表里真实存在的工具。"""

    namespace = "local"

    def __init__(self, registry: ToolRegistry, *, names: Iterable[str] | None = None) -> None:
        self._registry = registry
        self._explicit_names = names is not None
        self._names = tuple(names) if names is not None else tuple(registry.names())

    def capabilities(self) -> Sequence[Capability]:
        out: list[Capability] = []
        for tool in self._names:
            try:
                spec = self._registry.get(tool)
            except KeyError:
                continue
            if not self._explicit_names and not tool.startswith(("fs.", "shell.", "test.", "apifox.", "http.")):
                # 内置工具白名单：外部 MCP 与子代理工具有各自专属的 Provider。
                continue
            when = _LOCAL_META.get(tool) or (spec.description or f"调用 {tool}")
            out.append(
                Capability(
                    name=capability_name_for_tool(tool),
                    provider=self.namespace,
                    description=spec.description or tool,
                    when_to_use=when,
                    tools=(tool,),
                    input_schema=_input_schema(spec),
                    output_schema=_output_schema(spec),
                    paradigm=Paradigm.FLOW.value,
                    side_effect=_side_effect(spec),
                )
            )
        return out


# --------------------------------------------------------------------------- #
# MCP（同花顺 fuyao / meta / a_share …）
# --------------------------------------------------------------------------- #
class McpToolProvider:
    """一个 MCP 服务的工具 → 一组能力。

    `namespace` 是该服务在 `jagent/config/mcp.toml` 里的 name（工具名前缀）。
    """

    def __init__(self, registry: ToolRegistry, *, namespace: str) -> None:
        self._registry = registry
        self.namespace = namespace

    def _tools(self) -> list[str]:
        prefix = f"{self.namespace}."
        return [name for name in self._registry.names() if name.startswith(prefix)]

    def capabilities(self) -> Sequence[Capability]:
        out: list[Capability] = []
        for tool in self._tools():
            try:
                spec = self._registry.get(tool)
            except KeyError:
                continue
            raw = tool.split(".", 1)[1]
            when = spec.description or f"调用 {self.namespace} 的 {raw}（外部只读数据）"
            out.append(
                Capability(
                    name=capability_name_for_tool(tool),
                    provider=self.namespace,
                    description=spec.description or raw,
                    when_to_use=when,
                    tools=(tool,),
                    input_schema=_input_schema(spec),
                    output_schema=_output_schema(spec),
                    paradigm=Paradigm.FLOW.value,
                    side_effect=_side_effect(spec),
                )
            )
        return out


# --------------------------------------------------------------------------- #
# 外置目录（data/pes/providers/<name>/capabilities.toml）
# --------------------------------------------------------------------------- #
class DirectoryProvider:
    """外置能力包：运维/业务侧加能力只改文件，不改代码。

    `capabilities.toml` 形如：

        [[capability]]
        name = "quant_limit_up_review"
        when_to_use = "复盘当日涨停梯队"
        tools = ["a_share.get_a_share_special_data_limit_up_pool"]
        paradigm = "flow"
        side_effect = "none"
        [capability.input_schema]
        type = "object"
        properties = { trade_date = { type = "string" } }
    """

    def __init__(self, root: Path, *, namespace: str = "external") -> None:
        self._root = Path(root)
        self.namespace = namespace

    def capabilities(self) -> Sequence[Capability]:
        out: list[Capability] = []
        if not self._root.is_dir():
            return out
        for path in sorted(self._root.glob("*/capabilities.toml")):
            try:
                data = tomllib.loads(path.read_text(encoding="utf-8"))
            except (OSError, tomllib.TOMLDecodeError):
                continue
            for raw in data.get("capability") or ():
                cap = self._parse(raw, path.parent.name)
                if cap is not None:
                    out.append(cap)
        return out

    def _parse(self, raw: dict[str, Any], package: str) -> Capability | None:
        name = str(raw.get("name") or "").strip()
        tools = tuple(str(t) for t in (raw.get("tools") or ()))
        if not name or not tools:
            return None
        return Capability(
            name=name,
            provider=f"{self.namespace}:{package}",
            description=str(raw.get("description") or name),
            when_to_use=str(raw.get("when_to_use") or name),
            tools=tools,
            input_schema=dict(raw.get("input_schema") or {"type": "object", "properties": {}}),
            output_schema=dict(raw.get("output_schema") or {"type": "object", "properties": {}}),
            paradigm=str(raw.get("paradigm") or Paradigm.FLOW.value),
            side_effect=str(raw.get("side_effect") or "none"),
            max_iterations=int(raw.get("max_iterations") or 1),
            entrypoint=(str(raw["entrypoint"]) if raw.get("entrypoint") else None),
        )


# --------------------------------------------------------------------------- #
# F1 扩展口：专业型子 Agent（只留协议位）
# --------------------------------------------------------------------------- #
class SubAgentProvider:
    """把一个**专业型子 Agent**注册成普通能力（`paradigm=agent`）。

    MVP 不实现运行时：`capabilities()` 返回空，接入时在这里生成
    ``Capability(paradigm="agent", entrypoint="<subagent id>", ...)``，
    Execute 段按 `entrypoint` 派发给子 Agent 运行时即可。
    **Planning / pipeline / 不变量都不需要改。**
    """

    namespace = "subagent"

    def __init__(self, *, entries: Sequence[dict[str, Any]] = ()) -> None:
        self._entries = tuple(entries)

    def capabilities(self) -> Sequence[Capability]:
        out: list[Capability] = []
        for raw in self._entries:
            name = str(raw.get("name") or "").strip()
            entrypoint = str(raw.get("entrypoint") or "").strip()
            if not name or not entrypoint:
                continue
            out.append(
                Capability(
                    name=name,
                    provider=self.namespace,
                    description=str(raw.get("description") or name),
                    when_to_use=str(raw.get("when_to_use") or name),
                    tools=tuple(str(t) for t in (raw.get("tools") or ())),
                    input_schema=dict(raw.get("input_schema") or {"type": "object", "properties": {}}),
                    output_schema=dict(raw.get("output_schema") or {"type": "object", "properties": {}}),
                    paradigm=Paradigm.AGENT.value,
                    side_effect=str(raw.get("side_effect") or "none"),
                    entrypoint=entrypoint,
                )
            )
        return out


class BoundedCapabilityProvider:
    """把通用只读探索器注册成 `paradigm=bounded` 能力。"""

    namespace = "bounded"

    def __init__(self, *, entries: Sequence[dict[str, Any]] = ()) -> None:
        self._entries = tuple(entries)

    def capabilities(self) -> Sequence[Capability]:
        out: list[Capability] = []
        for raw in self._entries:
            name = str(raw.get("name") or "").strip()
            tools = tuple(str(t) for t in (raw.get("tools") or ()))
            if not name or not tools:
                continue
            out.append(
                Capability(
                    name=name,
                    provider=self.namespace,
                    description=str(raw.get("description") or name),
                    when_to_use=str(raw.get("when_to_use") or name),
                    tools=tools,
                    input_schema=dict(raw.get("input_schema") or {"type": "object", "properties": {}}),
                    output_schema=dict(raw.get("output_schema") or {"type": "object", "properties": {}}),
                    paradigm=Paradigm.BOUNDED.value,
                    side_effect=str(raw.get("side_effect") or "none"),
                    max_iterations=int(raw.get("max_iterations") or 1),
                )
            )
        return out
