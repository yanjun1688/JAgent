"""一次回答的组成：事实块 + 解读（统一入口，advice/unified wave D1）。

四条交付路径（run 收尾 / 建议草稿 / E19 合成 / 闲聊 reply）从这里组装，
不再各拼一套——路径漂移是 `safe` 崩溃、E19 丢 delivery、双 fallback 矛盾的
共同根因（同一个东西写了两遍）。

规则只有三条：

- **事实由代码给**：``facts`` 是受信组件渲染的文本，模型碰不到；
- **解读由模型给**：``interpretation`` 不参与判定，也不被逐字检查；
- **没有事实就没有回答**：两者都空时 text 为空，调用方必须自己兜底。
"""

from __future__ import annotations

from typing import Any

from ..contracts import Delivery


def compose_answer(
    facts: str,
    interpretation: str = "",
    *,
    fallback: dict[str, Any] | None = None,
) -> Delivery:
    """事实块 + 解读 → ``Delivery``。

    ``text`` 是面板气泡的正文（事实在前、空行、解读在后）；``facts`` /
    ``interpretation`` 分开放，UI 想分块渲染时不必再切字符串。
    ``fallback`` 只表达"模型没给出话"这一类降级，不参与档位判定。
    """

    facts_text = (facts or "").strip()
    interpretation_text = (interpretation or "").strip()
    text = "\n\n".join(part for part in (facts_text, interpretation_text) if part)
    #: ``fallback`` 总是显式给出布尔值：空 dict 会让消费方分不清"没降级"与"没这个字段"。
    normalized = dict(fallback) if fallback else {"bool": False, "reason": ""}
    return Delivery(
        text=text,
        facts=facts_text,
        interpretation=interpretation_text,
        fallback=normalized,
    )
