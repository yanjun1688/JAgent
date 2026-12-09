"""Planner 的纯工具函数（内部模块）：序列化、工具描述、证据声明。"""

from __future__ import annotations

import json
from typing import Any

from ...contracts import (
    EvidenceReq,
    PostconditionSpec,
    Provenance,
    ReadBackKind,
    ReadBackSpec,
    ToolSpec,
)
from ...skills import SkillInfo

#: 代码围栏的标记（解析用，不是 prompt）。
_FENCE = "```"


def _dump(value: Any, indent: int = 2) -> str:
    try:
        return json.dumps(value, ensure_ascii=False, indent=indent, allow_nan=False, default=repr)
    except (TypeError, ValueError):  # pragma: no cover - default=repr 已经兜住绝大多数
        return repr(value)


def _strip_fence(text: str) -> str:
    """容忍模型把 JSON 包在 ```json 围栏里；其余内容原样交给 json.loads。"""
    body = text.strip()
    if not body.startswith(_FENCE):
        return body
    lines = body.splitlines()[1:]
    if lines and lines[-1].strip().startswith(_FENCE):
        lines = lines[:-1]
    return "\n".join(lines).strip()


def _index(tools: list[dict[str, Any]] | None) -> dict[str, dict[str, Any]]:
    """`tools` 列表 → name → descriptor。名字不是非空字符串的条目直接忽略。"""
    indexed: dict[str, dict[str, Any]] = {}
    for item in tools or []:
        if not isinstance(item, dict):
            continue
        name = item.get("name")
        if isinstance(name, str) and name:
            indexed[name] = item
    return indexed


def _names(raw: Any) -> list[str]:
    """把 `observations` 读成字符串列表；形状不对就当没声明。"""
    if not isinstance(raw, (list, tuple)):
        return []
    return [item for item in raw if isinstance(item, str) and item]


def _spec_from_descriptor(descriptor: dict[str, Any]) -> ToolSpec:
    """descriptor（被裁剪过的工具声明）→ 只读 ToolSpec，供草稿自检使用。

    生产路径的 descriptor 来自 registry；这里只覆盖测试/裁剪场景，字段按新合同
    形状原样搬（缺什么就当没声明——不猜、不放宽）。
    """
    postconditions: list[PostconditionSpec] = []
    for item in descriptor.get("postconditions") or ():
        if not isinstance(item, dict) or not isinstance(item.get("id"), str):
            continue
        params = item.get("params")
        postconditions.append(
            PostconditionSpec(id=str(item["id"]), params=dict(params) if isinstance(params, dict) else {})
        )
    provenance: dict[str, Provenance] = {}
    raw_provenance = descriptor.get("observation_provenance")
    if isinstance(raw_provenance, dict):
        for name, value in raw_provenance.items():
            try:
                provenance[str(name)] = Provenance(str(value))
            except ValueError:
                continue
    read_back = None
    raw_read_back = descriptor.get("read_back")
    if isinstance(raw_read_back, dict):
        try:
            read_back = ReadBackSpec(
                kind=ReadBackKind(str(raw_read_back.get("kind"))),
                path_arg=str(raw_read_back.get("path_arg") or ""),
                expected_arg=str(raw_read_back.get("expected_arg") or ""),
            )
        except ValueError:
            read_back = None
    return ToolSpec(
        name=str(descriptor.get("name") or ""),
        version="1",
        args_schema={},
        observations=tuple(descriptor.get("observations") or ("ok",)),
        observation_provenance=provenance,
        postconditions=tuple(postconditions),
        read_back=read_back,
        opaque=bool(descriptor.get("opaque")),
    )


def _evidence_requirements(raw: Any) -> tuple[EvidenceReq, ...]:
    """把模型给的 ``evidence_requires`` 转成 ``EvidenceReq``，**本层不校验**。

    缺字段 / 空值 / 非对象条目一律落成空字符串，交给 plancheck 的草稿自检报
    ``PlanIssue``；``build`` 不会因为一条坏引用就抛新的校验错误、丢掉整份草稿。
    """
    if not isinstance(raw, list):
        return ()
    required: list[EvidenceReq] = []
    for item in raw:
        if not isinstance(item, dict):
            required.append(EvidenceReq(step_id="", field=""))
            continue
        step = item.get("step_id")
        field = item.get("field")
        required.append(
            EvidenceReq(
                step_id=step.strip() if isinstance(step, str) else "",
                field=field.strip() if isinstance(field, str) else "",
            )
        )
    return tuple(required)


def _skill_block(info: SkillInfo) -> str:
    """一个 skill 的注入块：`### skill: <name>` 头 + 正文原样（不可读则占位）。"""
    try:
        body = info.path.read_text(encoding="utf-8-sig").strip()
    except (OSError, UnicodeDecodeError, ValueError):
        body = "（SKILL.md 不可读）"
    return f"### skill: {info.name}\n\n{body}\n"


def _compact_tool(tool: dict[str, Any]) -> dict[str, Any]:
    """喂给模型的紧凑描述：保留选工具/填参数必需的信息，丢掉长 schema。

    23 个 MCP 工具带完整 JSON Schema 会把 prompt 撑到几十 KB，慢模型直接超时；
    这里只留：名字、参数名与类型、必填项、观测名、副作用、短描述。
    """
    raw_args = tool.get("args")
    args: dict[str, Any] = raw_args if isinstance(raw_args, dict) else {}
    raw_properties = args.get("properties")
    properties: dict[str, Any] = raw_properties if isinstance(raw_properties, dict) else {}

    def _property(value: Any) -> Any:
        if not isinstance(value, dict):
            return None
        item: dict[str, Any] = {"type": value.get("type")}
        # 枚举必须保留：丢了它模型会瞎填（例如 adjust="qfq" 而工具只收 forward/backward）。
        enum = value.get("enum")
        if isinstance(enum, list) and enum:
            item["enum"] = enum[:8]
        description = value.get("description")
        if description:
            item["desc"] = str(description)[:60]
        return item

    return {
        "name": tool.get("name"),
        "args": {
            "required": list(args.get("required") or []),
            "properties": {key: _property(value) for key, value in properties.items()},
        },
        "observations": list(tool.get("observations") or []),
        # D-062：后置条件是数据；Planner 只从合同里选 id，不写表达式。
        "postconditions": [
            {"id": item.get("id"), "params": item.get("params") or {}}
            for item in (tool.get("postconditions") or [])
            if isinstance(item, dict) and isinstance(item.get("id"), str)
        ],
        "opaque": bool(tool.get("opaque")),
        "side_effect": tool.get("side_effect"),
        "readonly": tool.get("readonly"),
        "description": str(tool.get("description") or "")[:160],
    }


def _as_float(value: Any) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):  # pragma: no cover - IntentDecision 的 confidence 一定是数
        return 0.0
