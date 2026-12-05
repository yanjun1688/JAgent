"""Planner 的工具选择阶段（内部模块，独立于起草）。"""

from __future__ import annotations

from typing import Any

from ...llm_text import parse_model_json_object
from ...ports import ModelPort, ModelUnavailable


class ToolSelector:
    """先让模型只看「名字 + 一句话描述」挑工具；失败就退回全量。"""

    def __init__(
        self,
        model: ModelPort,
        *,
        select_threshold: int = 8,
        max_selected: int = 6,
        system: str = "",
    ) -> None:
        self._model = model
        self._select_threshold = max(1, int(select_threshold))
        self._max_selected = max(1, int(max_selected))
        self._system = system

    def select(self, *, text: str, tools: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """返回原 descriptor 列表的子集（保持原顺序）；不需要/失败则返回全量。"""
        if len(tools) <= self._select_threshold or not (text or "").strip():
            return tools

        catalog = "\n".join(f"- {tool.get('name')}: {str(tool.get('description') or '')[:120]}" for tool in tools)
        prompt = f"用户请求：\n{(text or '').strip()[:1500]}\n\n工具目录：\n{catalog}\n\n只输出 JSON。"
        try:
            reply = self._model.complete(
                system=self._system.replace("{limit}", str(self._max_selected)),
                prompt=prompt,
                temperature=0.0,
            )
        except ModelUnavailable:
            # 模型层不可用不是「选择失败」：不退回全量再打一次，交给 plan() 统一包成 outage。
            raise
        except Exception:  # noqa: BLE001 - 选择失败不阻断，退回全量
            return tools

        picked = self.parse_selection(str(getattr(reply, "text", "") or ""))
        if not picked:
            return tools
        chosen = [tool for tool in tools if tool.get("name") in picked]
        # 模型挑的名字一个都对不上：退回全量，让 planner 自己判断。
        return chosen or tools

    def parse_selection(self, raw: str) -> list[str]:
        try:
            data = parse_model_json_object(raw)
        except ValueError:
            return []
        items = data.get("tools")
        if not isinstance(items, list):
            return []
        picked = [item for item in items if isinstance(item, str) and item.strip()]
        return picked[: self._max_selected]
