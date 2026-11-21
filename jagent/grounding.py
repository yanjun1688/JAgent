"""JAgent v8 · 数字声明登记（D-057 之后：对账语法退役，只留"登记"）。

沿革（I9）：本模块曾承载"正文数字 ⊆ 证据"的逐字对账语法（抽取/豁免/等价写法）。
D-057 退役了这条军备竞赛——散文数字的写法不可穷举（舍入/约数/改写……），逐字
对账是打不赢的；数字的诚实改由 :mod:`jagent.slot_render` **构造性保证**：用户
可见数字只有代码从观测填入的才 grounded，模型手写数字一律 unverified（照投 +
免责注）。

这里只剩两样：

- ``number_claims``：登记文本里带计量单位的数字声明（R3 口径）——免责注、
  评估与日志用，**只登记、不做真假判定**；
- 检查 id 常量（``numbers.grounded`` / ``citations.grounded`` / ``directives.absent``）。

"什么算数字"的语法已随对账一起退役；槽位渲染（slot_render）是数字进正文的
唯一合法通道（I9：一个检查只有一份实现——现在是"没有检查，只有构造"）。
"""

from __future__ import annotations

import re

#: 检查 id：写进 ``gate.checked.checks[]`` / ``advice.delivered.delivery.checks[]``。
CHECK_NUMBERS = "numbers.grounded"
CHECK_CITATIONS = "citations.grounded"
CHECK_DIRECTIVES = "directives.absent"

#: "数字声明"（R3 口径）：带计量单位的数字才值得当作断言——百分比、四位年份、
#: 金额（元/万/亿/美元/港元/块钱）、倍数/成/个百分点。
NUMBER_CLAIM = re.compile(
    r"\d+(?:\.\d+)?\s*%"
    r"|\d{4}\s*年"
    r"|\d+(?:\.\d+)?\s*(?:元|万|亿|美元|港元|块钱)"
    r"|\d+(?:\.\d+)?\s*(?:倍|成|个百分点)"
)


def number_claims(text: str) -> tuple[str, ...]:
    """R3 口径（没有证据包 / 手写数字）：只报告"这里有数字声明"，不做真假判定。

    D-057 之后它也是 grounded 出口的**登记员**：散文里的数字声明一律意味着
    该投递只能是 unverified（grounded 数字只能来自槽位渲染的代码填充）。
    """

    return tuple(match.group(0) for match in NUMBER_CLAIM.finditer(text))
