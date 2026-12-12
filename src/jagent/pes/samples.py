"""观测结构样本：让 Planning 知道工具**实际**返回什么形状。

第一性原理：Planning 只有能力描述，而 MCP 工具的 `data` 常常是不透明对象
（schema 里写 `{}`），模型只能猜层级。猜错的代价是整条链失败（B5）。

这里的样本不是"事实"、不参与判定，只是**提示**：每次成功执行后记下返回的
键结构（不含数据本体），下次规划时放进提示词。即使样本过期，绑定阶段仍会
容错并在失败时给出可用键，所以它只是"减少猜错"，不是"必须正确"。
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from typing import Any

from .harness.binding import describe_shape


class ObservationSampleBook:
    """按工具记录最近一次成功返回的结构样本（内存级，进程内共享）。"""

    def __init__(self, *, max_tools: int = 24, max_chars_per_tool: int = 600) -> None:
        self.max_tools = max_tools
        self.max_chars_per_tool = max_chars_per_tool
        self._samples: dict[str, str] = {}

    def record(self, tool: str, observations: Mapping[str, Any]) -> None:
        if not tool or not observations:
            return
        shape = json.dumps(describe_shape(dict(observations)), ensure_ascii=False)
        if len(shape) > self.max_chars_per_tool:
            shape = shape[: self.max_chars_per_tool] + "…"
        self._samples[tool] = shape
        while len(self._samples) > self.max_tools:
            self._samples.pop(next(iter(self._samples)))

    def sample_for(self, tool: str) -> str | None:
        return self._samples.get(tool)

    def describe(self) -> str:
        """给提示词用的一段文本；没有样本时返回空串（提示词里也不出现这一节）。"""
        if not self._samples:
            return ""
        return "\n".join(f"- {tool}: {shape}" for tool, shape in sorted(self._samples.items()))

    def clear(self) -> None:
        self._samples.clear()
