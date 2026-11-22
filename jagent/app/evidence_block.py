"""建议侧的事实块：证据表（advice/unified wave D2）。

run 的事实是"执行结果"；建议的事实是"取到了什么"。两者都由代码写。

显示规则（用户裁决 2026-11-22）：

- **「未取到」置顶**：缺什么先看到，再看拿到了什么；
- 默认**只显示计划声明过的字段**（``evidence_requires``）——不 dump 全部观测，
  既避免密钥/大载荷进气泡，也避免 240 个字段的人肉对账；
- ``expand=True`` 才展开全部观测（面板上的"展开全部观测"开关，默认关）；
- 长值截断并注明；失败的步骤仍然列出（状态就是事实）。
"""

from __future__ import annotations

from collections.abc import Sequence

from ..contracts import EvidenceBundle, EvidenceItem, EvidenceReq

#: 没有证据时的固定说法：如实说"没取数"，不留空白让人猜。
NO_EVIDENCE = "（本次没有取数）"

#: 单条观测的默认截断长度。
DEFAULT_VALUE_CHARS = 600


def _clip(text: str, limit: int) -> str:
    one = " ".join(str(text).split())
    if len(one) <= limit:
        return one
    return one[:limit].rstrip() + "…（截断）"


def _missing_line(missing: Sequence[EvidenceReq]) -> str:
    """缺什么：第一行先说，最多列 6 项。"""

    shown = [f"{req.step_id}.{req.field}" for req in missing[:6]]
    extra = len(missing) - len(shown)
    tail = f" 等 {len(missing)} 项" if extra > 0 else ""
    return "未取到：" + "、".join(shown) + tail


def _declared_by_step(requires: Sequence[EvidenceReq]) -> dict[str, tuple[str, ...]]:
    declared: dict[str, list[str]] = {}
    for req in requires:
        declared.setdefault(req.step_id, []).append(req.field)
    return {step: tuple(dict.fromkeys(fields)) for step, fields in declared.items()}


def _value_lines(item: EvidenceItem, fields: tuple[str, ...], limit: int) -> list[str]:
    """这一步的字段行：只渲染 ``fields`` 里出现过的键（``expand`` 时传全部）。"""

    observations = dict(item.observations or {})
    lines: list[str] = []
    for field in fields:
        value = observations.get(field)
        if value in (None, ""):
            lines.append(f"   {field} = （未取到）")
            continue
        mark = "…（截断）" if field in item.truncated else ""
        lines.append(f"   {field} = {_clip(value, limit)}{mark}")
    return lines


def render_evidence(
    evidence: EvidenceBundle | None,
    requires: Sequence[EvidenceReq] = (),
    missing: Sequence[EvidenceReq] = (),
    *,
    expand: bool = False,
    value_chars: int = DEFAULT_VALUE_CHARS,
    max_items: int = 12,
) -> str:
    """证据 → 事实块（纯函数）。

    ``requires`` 是计划声明的证据项；``missing`` 是其中没拿到的
    （通常来自 :func:`jagent.evidence.missing`，这里不重算）。
    """

    lines: list[str] = ["【事实】"]
    if missing:
        lines.append(_missing_line(missing))
    if evidence is None or not evidence.items:
        lines.append(NO_EVIDENCE)
        return "\n".join(lines)

    declared = _declared_by_step(requires)
    shown = evidence.items[:max_items]
    for index, item in enumerate(shown, start=1):
        head = f"{index}. {item.step_id} · {item.status or 'unknown'}"
        if item.seq:
            head += f"（seq {item.seq}）"
        lines.append(head)
        fields = tuple(item.observations or ()) if expand else declared.get(item.step_id, ())
        if fields:
            lines.extend(_value_lines(item, fields, value_chars))
        elif not expand:
            lines.append("   （没有声明要看的字段）")

    hidden = len(evidence.items) - len(shown) + max(0, evidence.omitted_steps)
    if hidden > 0:
        lines.append(f"…（还有 {hidden} 步未显示）")
    return "\n".join(lines)
