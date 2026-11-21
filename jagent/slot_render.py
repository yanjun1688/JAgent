"""JAgent v8 · 槽位渲染——用户可见数字的唯一合法通道（D-057）。

规则一句话：**用户看到的数字，只有代码从事实填进来的才算"已核对"；
模型手写的数字一律"未核验"（照投 + 免责注）；指令句硬拦。**

模型在草稿里用槽位引用观测：``[[step_id.field]]`` 或 ``[[step_id.field:.2f]]``
（``.Nf`` = 代码按 N 位小数做 ROUND_HALF_UP——**舍入由代码做**，语法永不承认
"手写舍入"：这是对"等价写法军备竞赛"的拆除，数字漂移在构造上不可能）。

失败语义（梯度统一，D-055/D-057）：解析失败（步骤/字段不存在、非数值带格式）
→ 该槽位替换为 :data:`MISSING` 并记入 unresolved，**照投 + 降档 unverified**，
绝不退模板——准确性问题只贴标签，不没收内容。

与 :mod:`jagent.grounding` 的分工：grounding 的数字对账语法随本模块退役
（D-057），只剩 ``number_claims``（手写数字声明登记，供免责注与评估）；
本模块是"数字从事实来"的构造性保证，不比对、不穷举。
"""

from __future__ import annotations

import json
import re
from collections.abc import Sequence
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Any, Mapping

#: 槽位语法：``[[step.field]]`` / ``[[step.field:.Nf]]``（N=0..9）。
#: 方括号避开 JSON 花括号（建议输出是 JSON 对象，字符串内嵌花括号要转义）。
SLOT = re.compile(r"\[\[([A-Za-z0-9_]+)\.([A-Za-z0-9_.]+?)(?::(\.[0-9]f))?\]\]")

#: 解析失败时的占位文本：如实告知缺数据，不冒充真值。
MISSING = "（数据缺失）"


@dataclass(frozen=True)
class SlotReport:
    """渲染报告：resolved 供 grounds 溯源，unresolved 供降档与免责注。"""

    resolved: tuple[tuple[str, str], ...]
    unresolved: tuple[str, ...]


def _observation_text(value: Any) -> str:
    """观测值 → 文本：dict/list 是 JSON 载荷（MCP data），原样序列化；其余按字符串。"""

    if isinstance(value, str):
        return value
    try:
        return json.dumps(value, ensure_ascii=False)
    except (TypeError, ValueError):
        return str(value)


def _format(value: str, fmt: str | None, raw_max_chars: int) -> str | None:
    """按格式说明渲染观测值；非数值带 ``.Nf`` → None（unresolved）。"""

    text = value.strip()
    if fmt is None:
        if len(text) > raw_max_chars:
            return text[:raw_max_chars].rstrip() + "…（截断）"
        return text
    try:
        number = Decimal(text)
    except InvalidOperation:
        return None
    digits = int(fmt[1:-1])
    return str(number.quantize(Decimal(1).scaleb(-digits), rounding=ROUND_HALF_UP))


def _walk(entry: Mapping[str, Any], parts: list[str]) -> str | None:
    """按点号路径在事实条目里行走：[[步.observations.data]] / [[步.data]] 都合法。"""

    current: Any = entry
    for part in parts:
        if isinstance(current, Mapping) and part in current:
            current = current[part]
        else:
            return None
    return _observation_text(current)


def render_slots(
    text: str,
    resolver: Mapping[str, Mapping[str, Any]],
    *,
    raw_max_chars: int = 400,
) -> tuple[str, SlotReport]:
    """把草稿里的槽位替换为事实值；返回（渲染后文本, 报告）。

    ``resolver`` 形如 ``{step_id: {field: 原始值}}``。文本里没有槽位时原样返回
    （空报告）——纯措辞草稿没有任何数字来源，是否 grounded 由调用方结合
    手写数字声明（``grounding.number_claims``）判断。无格式槽位的裸值按
    ``raw_max_chars`` 截断（调用方传入投递侧预算，D-046 口径）。
    """

    resolved: list[tuple[str, str]] = []
    unresolved: list[str] = []

    def _replace(match: re.Match[str]) -> str:
        step, field, fmt = match.group(1), match.group(2), match.group(3)
        entry = resolver.get(step, {})
        raw = _walk(entry, field.split("."))
        rendered = _format(_observation_text(raw), fmt, raw_max_chars) if raw is not None else None
        if rendered is None:
            unresolved.append(f"{step}.{field}")
            return MISSING
        resolved.append((step, field))
        return rendered

    out = SLOT.sub(_replace, text)
    return out, SlotReport(tuple(dict.fromkeys(resolved)), tuple(dict.fromkeys(unresolved)))


#: 制品槽位：[[step.artifact:N]]（N = 该步第 N 个制品，序号制——模型给不了
#: 哈希本体，D-048 教训：只给看得见的句柄，代码解析）。
ARTIFACT_SLOT = re.compile(r"\[\[([A-Za-z0-9_]+)\.artifact(?::(\d+))?\]\]")


@dataclass(frozen=True)
class ArtifactPart:
    """一个已解析的制品件：verbatim 摘录 + 全文 sha256 引用（审计可回查）。

    ``text`` 是摘录（可能截断），``full_chars`` 是全文长度——截断边界由块头
    声明（"逐字摘录前 N 字符，全文 M 字符"），承诺是"所引必逐字"。
    """

    step: str
    ordinal: int
    sha256: str
    text: str
    full_chars: int = 0


def split_artifact_slots(
    text: str,
    artifacts: Mapping[str, Sequence[tuple[str, str]]] | None,
    *,
    excerpt_chars: int = 2000,
) -> tuple[str, tuple[ArtifactPart, ...], tuple[str, ...]]:
    """草稿按制品槽位切分：返回（残余文本, 制品件列表, 未解析引用）。

    - 已解析：制品件携带 **verbatim 摘录**（超 ``excerpt_chars`` 截断并声明边界）
      与**全文 sha256 引用**——承诺是"所引必逐字 + 可回查"，不是全量倾倒；
    - 未解析（步骤不存在/序号越界）：残余文本中替换为 :data:`MISSING` 并记入
      未解析列表——软失败照投（梯度统一）；
    - 制品内容是**系统渲染**（来自档案柜），其中的数字不是模型手写——不计入
      手写数字登记。
    """

    resolved: list[ArtifactPart] = []
    unresolved: list[str] = []

    def _sub(match: re.Match[str]) -> str:
        step, ordinal_text = match.group(1), match.group(2)
        ordinal = int(ordinal_text) if ordinal_text else 0
        entries = (artifacts or {}).get(step, ())
        if ordinal >= len(entries):
            unresolved.append(f"{step}.artifact:{ordinal}")
            return MISSING
        sha256, content = entries[ordinal]
        shown = content[:excerpt_chars]
        resolved.append(ArtifactPart(step=step, ordinal=ordinal, sha256=sha256, text=shown, full_chars=len(content)))
        # 残余文本只留位置标记（交付本体块前置承载内容）：制品里的数字不是
        # 手写，留在 residual 会被 number_claims 误登记（审计修复）。
        return f"（交付本体：制品 {step}#{ordinal}，见上）"

    residual = ARTIFACT_SLOT.sub(_sub, text)
    return residual, tuple(resolved), tuple(dict.fromkeys(unresolved))
