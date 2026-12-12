"""从真实观测学到的输出结构（W1）。

第一性原理：Planning 需要知道"这个能力返回什么"，但 MCP 工具经常不声明
`outputSchema`，能力描述里就只剩一个不透明的 `data: {}`。既然我们已经真的
调用过它，就把**真实返回的结构**学下来，下一次规划直接用——这比让模型猜
字段名可靠得多。

边界（重要）：
- 学到的 schema **只做 Planning 的输入**，不自动加后置条件。它来自一次观测，
  可能不是全集；拿它当"合同"会让偶发缺字段变成假失败。
- 事件流仍是唯一真相；这里是派生缓存，可以随时删除重建。
- 与 `describe_shape` 同源：数组取首/中/尾并集，缺失的键从 `required` 里剔除。
"""

from __future__ import annotations

import json
import threading
import time
from collections.abc import Mapping
from dataclasses import replace
from pathlib import Path
from typing import Any

from .registry import ToolRegistry

#: 数组最多采样几个元素来推断 item 结构（首/中/尾）。
_SAMPLE_ELEMENTS = 3


def infer_observation_schema(observation: Mapping[str, Any]) -> dict[str, Any]:
    """把一次真实观测反推成 JSON Schema（够 Planning 读，不做严格校验）。"""
    schema = _infer(observation)
    return schema if isinstance(schema, dict) else {"type": "object", "properties": {}}


def _infer(value: Any) -> dict[str, Any]:
    if isinstance(value, Mapping):
        properties = {str(key): _infer(item) for key, item in value.items()}
        return {"type": "object", "properties": properties, "required": sorted(properties)}
    if isinstance(value, (list, tuple)):
        if not value:
            return {"type": "array", "items": {}}
        sampled = _sample_elements(value)
        merged = _merge([_infer(item) for item in sampled])
        return {"type": "array", "items": merged}
    if isinstance(value, bool):
        return {"type": "boolean"}
    if isinstance(value, int):
        return {"type": "integer"}
    if isinstance(value, float):
        return {"type": "number"}
    if value is None:
        return {"type": "null"}
    if isinstance(value, str):
        return {"type": "string"}
    return {"type": "object", "properties": {}}


def _sample_elements(values: Any) -> list[Any]:
    count = len(values)
    if count <= _SAMPLE_ELEMENTS:
        return list(values)
    middle = count // 2
    return [values[0], values[middle], values[-1]]


def _merge(schemas: list[dict[str, Any]]) -> dict[str, Any]:
    """合并多个元素的 schema：键取并集，`required` 取交集（缺失即非必填）。"""
    if len(schemas) == 1:
        return schemas[0]
    merged: dict[str, Any] = {"type": "object", "properties": {}}
    properties: dict[str, Any] = merged["properties"]
    required: set[str] | None = None
    for schema in schemas:
        if schema.get("type") != "object":
            # 元素类型不一致：放弃细化，交给 Planning 当自由对象。
            return {}
        for key, item in (schema.get("properties") or {}).items():
            properties.setdefault(key, item)
        keys = set(schema.get("required") or ())
        required = keys if required is None else (required & keys)
    merged["required"] = sorted(required or set())
    return merged


class ObservedSchemaStore:
    """按工具持久化"学到的输出结构"。

    存 `<数据根>/observed_schemas.json`；进程内加锁，写文件走"临时文件 + 替换"。
    """

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self._lock = threading.Lock()
        self._schemas: dict[str, dict[str, Any]] = {}
        self._load()

    # ------------------------------------------------------------------ io --
    def _load(self) -> None:
        if not self.path.is_file():
            return
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return
        tools = data.get("tools") if isinstance(data, dict) else None
        if not isinstance(tools, dict):
            return
        for tool, entry in tools.items():
            schema = entry.get("schema") if isinstance(entry, dict) else None
            if isinstance(schema, dict):
                self._schemas[str(tool)] = schema

    def _save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload = {"tools": {tool: {"schema": schema} for tool, schema in sorted(self._schemas.items())}}
        try:
            tmp = self.path.with_suffix(".json.tmp")
            tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
            tmp.replace(self.path)
        except OSError:
            # 派生缓存写不进去（只读盘/文件锁）不该让请求失败；下次再试。
            return

    # ---------------------------------------------------------------- read --
    def get(self, tool: str) -> dict[str, Any] | None:
        with self._lock:
            return self._schemas.get(tool)

    def tools(self) -> list[str]:
        with self._lock:
            return sorted(self._schemas)

    #: 提示词里最多列多少条；超出按字典序截断（避免提示词无界增长）。
    MAX_TOOLS = 24
    MAX_CHARS_PER_TOOL = 600

    def describe(self) -> str:
        """给 Planning 的一段文本；没有学到任何东西时返回空串。"""
        with self._lock:
            if not self._schemas:
                return ""
            lines = []
            for tool in sorted(self._schemas)[: self.MAX_TOOLS]:
                schema = json.dumps(self._schemas[tool], ensure_ascii=False, separators=(",", ":"))
                if len(schema) > self.MAX_CHARS_PER_TOOL:
                    schema = schema[: self.MAX_CHARS_PER_TOOL] + "…"
                lines.append(f"- {tool}: {schema}")
            return "\n".join(lines)

    # --------------------------------------------------------------- write --
    def record(self, tool: str, observation: Mapping[str, Any]) -> None:
        if not tool or not observation:
            return
        schema = infer_observation_schema(observation)
        with self._lock:
            if self._schemas.get(tool) == schema:
                return
            self._schemas[tool] = schema
            self._save()

    def last_updated(self, tool: str) -> float | None:
        """兼容调试：文件里没有时间戳时返回 None（结构比较才是去重依据）。"""
        return None if self.get(tool) is None else time.time()

    # -------------------------------------------------------------- 装配期 --
    def apply_to(self, registry: ToolRegistry) -> ToolRegistry:
        """给**没有声明**输出结构的工具补上"学到的结构"。

        只改 `observations_schema`，不动 `postconditions`——学来的结构不是合同。
        """
        enriched = registry
        for bundle in registry.bundles():
            if bundle.spec.observations_schema is not None:
                continue
            learned = self.get(bundle.spec.name)
            if learned is None:
                continue
            enriched = enriched.with_bundle(replace(bundle.spec, observations_schema=learned), bundle.fn)
        return enriched
