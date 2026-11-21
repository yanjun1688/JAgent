# JAgent v8 · 建议合规策略（advice policy）

POLICY_VERSION = 2

本文件随包发布并版本化。judge 全局移除后（D-053），本文件不再定义语义评审原则；
它只保留输出分级登记表——每条写进 prompt 的约束所对应的确定性传感器，
或显式登记"无 sensor（unverified）"。语义判断由 LLM 厂商的安全策略承担。

## 输出分级登记表（宪法 v2 I9）

规则：**每条写进 prompt 的约束，必须有一个确定性传感器（check id），或者在这里
显式登记为"无 sensor"**。只有约束没有检查 = 没控制；登记"无 sensor"不是免责，
而是承认这段输出的档位只能是 `unverified`（只标注、不当通过）。检查 id 的实现在
`jagent/grounding.py`，一个 id 只有一份实现。

sensor 列取值：`numbers.grounded` / `citations.grounded` / `directives.absent`，或
`unverified`（后接一句为什么没有传感器）。

| prompt | 约束（摘要） | sensor |
|---|---|---|
| router | type 只能是 gather/execute/advise；只分类不写计划 | unverified：分类结果由后续路径（有无 plan / 有无 evidence）间接校验，没有直接 sensor |
| planner | 每步必须有 verify；工具必须已注册；needs ⊆ observations；无环；步数上限 | unverified：由 plancheck 草稿自检 + Verifier 逐步断言兜底，不是单一 sensor |
| planner_rules | 硬约束与输出格式（外置自 config/prompts/planner_rules.md） | unverified：与 planner 同源，由 plancheck 草稿自检 + Verifier 逐步断言兜底 |
| planner_select | 只能从目录里选工具，不编造名字 | unverified：选中的名字进 planner 起草，未注册工具由 plancheck 拒绝 |
| propose | 不得给出可执行动作；不得承诺收益；结论不超出引用范围 | directives.absent |
| propose | 正文数字必须来自引用证据 | numbers.grounded |
| propose | 每个结论必须能指回观测（refs） | citations.grounded |
| repair | 必须输出完整计划；不得降低断言强度换通过 | unverified：应用前由 check_plan 复核（工具/断言/依赖），复核不过不应用 |
| reporter | 只写解读（判定/步数由系统渲染，不复述）；数字一律槽位化（[[步.字段]]）；手写数字=未核验 | numbers.grounded |
| reporter | 不得给出可执行动作指令或收益承诺 | directives.absent |


## Sensor 盘点（D-059 输出侧控制平面收编）

交付路径的每个确定性检查器：Guide 是谁、边界是否可知、存废决定。
"对自然语言做确定性对账"的检查器已全部退役（数字对账随 D-057、成败词表随 D-058）。

| sensor | Guide（prompt 约束） | 边界 | 存废 |
|---|---|---|---|
| 槽位渲染（slot_render） | 数字/判定/制品一律槽位引用 | 封闭集（正则+存表解析） | 保留（构造性保证，非对账） |
| number_claims 登记 | 数字一律槽位化；手写数字=未核验 | 封闭集（数字+单位，召回 100%） | 保留（标注员，不拦截） |
| citations.grounded（T1） | 每个结论指回观测（refs） | 封闭集（指针解析） | 保留 |
| evidence_incomplete（T1） | 证据契约（evidence_requires） | 封闭集（对照） | 保留（硬边界） |
| directives.absent 词表 | 不得给动作指令 | **开放集**（安全例外） | 保留为绊网：结构性后盾=审批闸门+沙箱（CaMeL 式，真防线不在词表） |
| ~~numbers 对账~~ | ~~正文数字⊆证据~~ | 开放集（误伤 22/27） | 退役（D-057） |
| ~~成败词表~~ | ~~不得改写判定~~ | 开放集（误杀读诗场景） | 退役（D-058） |

| reporter | 不得新增事实块里没有的结论；不得把推断写成事实 | unverified：开放集无 Sensor（D-059 成对退役裁决）——残余风险由分块标注（解读格恒 unverified）+ 系统判定/数据格并排承接 |

## Sensor 盘点（D-059 输出侧控制平面收编）
