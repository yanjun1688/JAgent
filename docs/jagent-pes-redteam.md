# 红队评审 · JAgent PES 架构 v1.1 的自我攻击与重构

> 方法：假设 v1.1 是错的，站在最强反对者立场找证据、反例与边界情况。
> 结论：**三条核心决策被推翻，一条策略性反转，两个实现 bug，一个缺失场景。** 但骨架（三段式 + 事件溯源 + 确定性执行）仍然成立，且修完之后比 v1.1 更小、更可靠。
> 本文档不替代 `jagent-pes-technical-architecture.md`；它是那份文档的前置修订提案。拍板后再出 v2。

---

## 0. 结论摘要

### 被推翻的三条

| # | v1.1 的主张 | 为什么错 | 证据等级 |
|---|---|---|---|
| **1** | **删掉 replan / repair**（D-PES-003），"失败即失败" | Plan-Execute 的主导失败模式正是**计划失效但不修订**；最优策略是**按损伤深度的阈值**决策；而 PES 的**串行计划结构**恰好使它对损伤最敏感 —— 我选了"最脆的结构 + 禁止补救"的组合 | **外部实证 + 理论** |
| **2** | **能力矩阵是 LLM 的唯一可见面**（D-PES-005），MVP 限 6 个能力 | 这成立的前提是**领域封闭、能力集稳定已知**（淘宝的潜力预估/流量分配/流量诊断就是这样）。通用 Agent 下能力矩阵要么粗到无法表达任务，要么细成工具列表换名字 | **逻辑推导 + 反例** |
| **3** | **I5：Execute 阶段零模型调用** | 淘宝原文自己写"**按任务匹配计算范式**"（子 Agent 可以是规则、可以是模型头）。一刀切禁止，把 PES 的核心优势（按任务分配确定性）误读成了"全程无模型" | **一手材料** |

### 一个策略性反转

**v1.1 建议「先大改重写（22 天），再验证」。红队结论是这个顺序错了。**

证据：设计里有 6 个决策依赖"任务长什么样"（能力粒度、阈值、并行度、写回目标、验收标准、clarify 必要性），而 v1.1 **从头到尾没有定义一个具体任务**。在不知道任务的情况下设计能力矩阵，等于先造锁再找门。

**正确顺序是先做减法跑通窄域（≤2 周），再抽架构。**

### 两个实现 bug（不是观点分歧，是设计错误）

| # | Bug | 后果 |
|---|---|---|
| 4 | `FrozenPlan` **没有快照能力/工具契约** | 能力热更新后，执行期 `I7` 白名单校验会拿实时注册表去比一个旧计划 → 合法计划被判非法，或工具被换后静默执行错的东西。V8 用 `tool_snapshot` 解决过，我丢了 |
| 5 | **"引擎无状态"是假的** | V8 `writer.py` 用 `self.writer.world`（跨 run 共享的可变 fold）。我的 `I4`（AST 扫 `self.x =`）**测不到这个**，给出虚假信心 |

### 一个缺失场景

| # | 缺口 | 后果 |
|---|---|---|
| 6 | **没有 Clarify 出口** | 我把 V8 的 Router+Clarify 连同 advice 路径一起删了，但**澄清 ≠ 建议**。模糊输入下 Planning 只能瞎猜，然后失败，然后用户重发 —— 而 PES 明确禁止请求内重来 |

### 仍然成立的（不是全盘否定）

事件溯源与回放 · 计划冻结作为**稳定锚点** · 执行面确定性 · 三阶段可归因 · 无状态化方向 · 能力矩阵作为**领域预设**（而非通用抽象）· 删掉 advice 路径 · 62% 复用。

---

## 1. 攻击清单（12 条）

| # | 攻击 | 严重度 | 是否成立 |
|---|---|---|---|
| A1 | 删 replan 放大了 Plan-Execute 主导失败模式 | 🔴 致命 | **成立，推翻** |
| A2 | 通用 Agent + 能力矩阵不兼容（抽象泄漏） | 🔴 致命 | **成立，须选领域** |
| A3 | I5「零模型调用」过强，误读淘宝 | 🟠 高 | **成立，须改写** |
| A4 | 全文没有定义一个验收任务 | 🟠 高 | **成立，重大缺口** |
| A5 | 「引擎无状态」是假的，I4 测不到真状态 | 🟠 高 | **成立，设计错误** |
| A6 | FrozenPlan 缺契约快照 | 🟠 高 | **成立，设计错误** |
| A7 | 没有 Clarify 出口 | 🟠 高 | **成立，缺失** |
| A8 | 并发/取消/阻塞模型完全未定义 | 🟡 中 | 成立（显式未定义） |
| A9 | 通用场景的 writeback 白名单没有真实业务目标，I6 仪式化 | 🟡 中 | 成立 |
| A10 | 阶段 AB（StageBindings）对 MVP 过早 | 🟡 中 | 成立，可简化 |
| A11 | 单步任务被强加一次规划调用（纯开销） | 🟡 中 | 部分成立（D-PES-012 已部分缓解） |
| A12 | 22 天工期乐观（V8 的 runner 965 行 ≈ 我要用 250 行重做） | 🟡 中 | 成立 |

---

## 2. 致命攻击详述

### A1 · 删掉 replan 是错的（最重的一条）

#### 指控

v1.1 的 D-PES-003 写着「失败即失败，重来是新请求」，并把它做成了不变量 I1/I2（计划不可变、零重规划）。**这是一个教科书级的错误组合。**

#### 证据 1：这是 Plan-and-Execute 的已知主导失败模式

一项 2026 年的实证研究报告（*Scientific Reports*）在工具扰动环境下统计 agent 失败模式，结论是：

> **the dominant failure mode for Plan-and-Execute is plan-invalidation without revision**（116–150 episodes per environment under tool perturbations）

（[s41598-026-72720-7](https://www.nature.com/articles/s41598-026-72720-7)）

也就是说：**"计划失效了但没修订"是这条路最主要的死法。而我的设计把它写成了硬约束。**

#### 证据 2：最优策略是阈值，不是禁令

《When AI Agents Should Repair, Replan, or Abandon: A Threshold Theory of Plan Commitment》（[arXiv:2611.19663](https://arxiv.org/abs/2611.19663)）直接回答"该修、该重规划、还是该放弃"：

> "a recent benchmark finds **no fixed strategy dominates**. ... The optimal policy is **a threshold in effective disruption depth**: repair shallow damage, replan after deep damage, and abandon the goal when even a fresh plan is not worth its cost."

三个可直接落地的结论：

1. **没有固定策略最优** —— "永远 replan" 和 "永不 replan" 都错。
2. **阈值依赖计划结构**：`R(G)` 度量依赖路径对数，单个坏动作会迫使 `1+R(G)/n` 个动作重新校验。
3. **致命的一句**：
   > "a **fully serial plan** switches to replanning at raw damage about **w times smaller** than a plan of w parallel chains."

#### 证据 3：我的方案正好是"全串行"

PES 的 `PlanDraft` 是 `t1 → t2 → t3` 的链式任务（`depends_on` 逐级引用）。**这是全串行计划** —— 按上面的理论，它对损伤的容忍度是并行计划的 **1/w**，最需要 replan。

**所以我把"最脆的计划结构"和"禁止唯一的补救手段"配在了一起。** 这不是保守，是自毁。

#### 证据 4：禁掉 replan 的版本是被当作 ablation 基线

一项机器人长程任务的对照实验（[DynaHarness, arXiv:2609.40306](https://arxiv.org/abs/2609.40306)）里，把 replan / 能力替换 / 动态重排全部关掉、只做"固定重试 + 计划重执行"的条件，被明确标注为削弱基线：

> "It disables failure/escalation-triggered replanning, capability substitution, dynamic reordering, recovery insertion... Failures instead invoke fixed retries and plan reexecution."

而完整动态执行 **74.0%** vs 名义单步重规划 **63.9%**。**能替换能力、能按需重规划，比固定策略高 10 个点。**

#### 证据 5：短任务上 plan-first 本来就更贵

计划-执行 vs 反应式的成本前沿分析显示，plan-then-execute 的每次尝试成本最高（多一次规划调用），大约在 **H ≈ 14** 才低于 ReAct（[成本前沿分析](https://huggingface.co/datasets/thaki-AI/daily-paper-2026-09-26-planning-vs-reactive-cost-frontier)）。

而我的 `budget.max_steps = 8` —— **落在 ReAct 更便宜的那一侧**。对 8 步以内的任务，PES 的规划开销是净损失，换来的是确定性。这个交换在**长程且重复**的任务上划算（淘宝的冷启决策每天上万次、形态固定），在**短、杂、一次性**的任务上不划算。

#### 反例（最小可复现的思想实验）

任务："查一下 `config/pes.toml` 里的 `max_steps` 是多少，如果大于 10 就改成 10。"

`schema_valid` 那一步的断言会失败 —— 实际值是 8，不大于 10，所以"改"的步骤不该执行。

按 v1.1：断言失败 → 标记 failed → **跳过下游** → `request.completed`，报告"未修改"。技术上「正确」（没做不该做的事），但用户真正要的是"已经是 8 了，不用改"这个**结论**。而我的一刀切设计里，**没有任何环节能表达"因为条件不成立所以不做"** —— 因为那需要重新理解计划，也就是 replan。

这类任务在通用 Agent 里占比极高（"如果…就…"的条件式任务）。

#### 判定：**推翻 D-PES-003**

#### 但也不能回到 V8 的无限 repair

V8 是另一个极端：`max_repairs=2` + 每次修复可能改计划 + 只重跑受影响分支，没有"损伤深度"概念。理论说"repair 会累积 patch debt，直到 debt 超过 repair 的收益才重建"。V8 缺少这个"重建"的判断。

**正确答案在中间：阈值承诺策略。** 见 §4.1。

---

### A2 · 通用 Agent 与能力矩阵不兼容

#### 指控

D-PES-005 说"能力矩阵是 LLM 的唯一可见面，MVP 限 6 个能力"。但**"通用 Agent" 与 "6 个能力" 是矛盾的**。

#### 为什么淘宝能这么做

GrowBrain 的能力是：潜力评估、流量分配、流量诊断。**三个都是稳定、封闭、I/O 固定的业务服务**。任务空间是"内容冷启"这一件事，Planning 的工作量是"挑 1-3 个"，本质是**路由**，不是**规划**。

淘宝原文也没说这是通用架构 —— 它说"新场景通过配置层组合已有子 Agent"，是**领域内的装配**。

#### 通用 Agent 下会怎样

一个通用任务需要"读文件 → grep → 解析 → 写配置 → 跑测试"。这需要：
- 6 个预置能力覆盖不了（组合爆炸）
- 每个能力的 `input_schema` 要预先写好所有可能参数
- 新的组合需求每天出现，每个都要新增 capability → 能力矩阵变成第二套工具系统

**结论：能力矩阵在通用 Agent 上会退化成"工具列表换了个名字"，而且更僵**（因为多了一层预组合，灵活性比直接用工具更差）。这个抽象泄漏是根本性的。

#### 能挽救吗

部分可以，但要承认代价：

| 方案 | 代价 |
|---|---|
| **选一个封闭领域做 MVP** | 放弃"通用"，但 PES 的前提成立 |
| 能力矩阵 = **可选宏**，Plan 最小单元仍是 tool+args | 保住通用性，但回到 V8 的 tool-level planning（prompt 变大，需 tool_selector 收窄） |
| 两层：Capability（少而稳）做主干，`tool_call` 类能力做逃生舱 | 需要额外设计"逃生舱"的约束，容易失控 |

#### 判定：**推翻"通用 + 能力矩阵"的组合**。必须二选一。

---

### A3 · I5「零模型调用」过强，而且误读了淘宝

#### 指控

我把淘宝的 **Executive 阶段 LLM 不参与** 理解成了一条硬约束 I5：`model.called` 的 `stage` 必须 ∈ `{planning, summarizing}`，执行期出现即测试失败。

#### 一手材料不支持这个读法

淘宝原文写着（§3 核心设计 2）：

> "**Agent 矩阵分工，按任务匹配计算范式。** 实践阶段，我们不用一个大模型端到端解决所有问题，而是拆成多个职责专一的子 Agent"

他们强调的是**每个子 Agent 可以有不同的计算范式**（规则 / 模型头 / LLM），不是"执行期绝不能有模型"。潜力预估 Agent 本身就是模型，流量分配 Agent 是 CoT 蒸馏后的轻量模型 —— **执行期当然有模型**，只是模型被收在能力内部，不参与调度。

#### 正确的约束是什么

要锚住的不是"Execute 阶段零模型"，而是：

1. **模型不参与调度**（不决定下一步做什么）—— 这条是 PES 的灵魂。
2. **模型调用有界**（在声明了 `paradigm="bounded"` 的能力内，受 `max_iterations` 与 `timeout_s` 硬约束）。
3. **模型输出不改变计划**（不能产生 `plan.*` 事件）。

这三条合起来才是淘宝的意思，而且比 I5 更强 —— 因为它允许"一个能力内部跑一次有界 ReAct"，同时禁止"整条链路被模型牵着走"。

#### 判定：**改写 I5**。见 §4.7。

---

### A4 · 全文没有定义一个验收任务

#### 指控

v1.1 的 §1.3 列了 G1–G7 七个目标，全是**架构性质**（不迭代、无状态、可回放）。**一个功能目标都没有。**

对比：
- 淘宝有具体场景（内容冷启流量分配），有 ROI 指标
- V8 有具体场景（API 测试），有 eval 任务集
- V9 的 `s1.md` 有 T1–T5 五个通用任务
- **v1.1 什么都没有**

#### 后果

6 个关键决策依赖任务形态：
- 能力粒度（6 个够不够）
- `repair_threshold` 取多少
- 计划的并行度（全串行 → 阈值要低）
- `writeback.target` 白名单有没有意义
- 需不需要 clarify
- 验收标准是什么

**没有任务，这些全是猜的。** 这也是 A12（工期乐观）的根因 —— 估不出来是因为不知道要做什么。

#### 判定：**重大缺口，必须在 v2 里补 3–5 个具体任务，并逐个验证可表达性。**

---

### A5 · 「引擎无状态」是假的

#### 指控

I4 说"`pes/` 服务类无请求级实例字段，AST 扫 `self.x =`"。但这个测试**测不到真正的状态**。

#### 真状态在哪

V8 `harness/executor.py:322`：

```python
frozen = self.writer.world.runs[run_id].tool_snapshot
```

`Writer` 持有一个可变的 `world`（fold 出来的全局视图），**跨 run 共享**。它是：
- 一个长生命周期的可变对象
- 通过依赖注入传给 executor
- AST 扫 `pes/` 里 `self.x =` **完全看不到它**

所以 v1.1 的"无状态"只是"我的新类没有字段"，**运行时状态仍在 `writer.world` 里**。多请求并发时，fold 视图是共享的 —— 与淘宝批评的 "Memory 污染" 是同一类问题，只是从 `Memory` 换成了 `World`。

#### 正确做法

每个请求拥有**自己的 fold 视图**（只折叠本 `request_id` 的事件），`Writer` 接收 request 作用域的 world 而不是全局 world。这改了 `writer.py`（原计划 T1 原样搬 → 变成 T2）。

**可测的不变量**才对：*"一个请求的 fold 视图只能包含该 request 的事件；两个并发请求的 world 对象不共享可变状态。"* 这比 AST 扫描有意义得多。

#### 判定：**设计错误，必须修**（v1.1 把 `writer.py` 放 T1 是错的）。

---

## 3. 次要但真实的缺陷

### A6 · FrozenPlan 缺契约快照

`plan.frozen` 只存 `task.capability` 名字。但能力支持运行时热更新（D-PES-005 的卖点）。

→ 计划冻结后能力被改/禁用，执行期 I7 校验会拿**实时注册表**比一个**旧计划**：要么误判非法，要么用新定义执行旧计划（参数语义可能变了）。

**修**：`FrozenPlan` 内嵌 `capability_snapshot` + `tool_snapshot`（V8 的 `contract_snapshot.py` 现成），执行期校验快照。V8 已经解决过这个问题，我丢了。

### A7 · 没有 Clarify 出口

我把 V8 的 `router.py` / `llm_router.py` / `clarify` 一起删了。但**澄清 ≠ 建议**：
- 建议路径（propose / 合规校验 / advice）确实该删 —— 通用 Agent 不需要"给建议而非执行"
- **澄清必须留** —— 模糊输入是通用 Agent 的常态

PES 三段式里没有它的位置，因为它是"输入补全"不是"执行阶段"。

**修**：Planning 的合法输出变成两种 —— `PlanDraft` **或** `ClarifyRequest`。选中后者 → 挂起 `waiting_input` → 用户补一句 → **重新 Planning**（新的一次，同一 request）。这不破坏"请求内不迭代"（澄清是补输入，不是改计划），LLM 调用变成 `2 + 澄清轮数`。

### A8 · 并发 / 取消 / 阻塞模型未定义

`POST /requests` 同步跑完，但一次请求 = 2 次 LLM（可能各 60s）+ N 次工具（wall 120s）→ **HTTP 请求可达 2–3 分钟**。而：

- V8 `executor.run_step` 是**同步**函数（`def`，用 subprocess）
- 在 async FastAPI handler 里直接调 = **阻塞事件循环**
- 放线程池 → SQLite 单写者 + 多线程 → 争用
- `POST /requests/{id}/cancel` 在同步执行中**无法生效**，除非协作式检查

**修**：明确写死（见 §4.6）。

### A9 · 通用场景的 writeback 是仪式

`target` 白名单是 `content_status` / `kv/*`。但通用 Agent 没有"内容状态"这种业务表 —— 这个白名单是从淘宝直接搬的业务概念。

结果：每个请求必须写回，但**没有真实目标**，只能往 `kv/answers/{id}` 塞一份答案副本（而答案本来就在 artifact 里）。**I6 变成了为满足不变量而造的仪式。**

**修**：条件化 —— *"若计划含 `side_effect != none` 的能力，则该请求必须有 writeback；纯读任务允许 `writeback=None`。"* 这样 I6 只在有意义时生效。

### A10 · 阶段 AB 对 MVP 过早

`StageBindings` + AB 分流 + 桶映射，是为"多实现并行灰度"准备的。但 MVP **每个阶段只有一个实现**。

按 V9 自己的教训（D-V9-022「为移除而构建」、D-V9-019「第二个真实场景出现才抽象」），这是**过早优化**。

**修**：砍掉 `stages.py` 与 AB 分流，用 `config_hash`（V8 已有）落 `run.started`，阶段耗时由 `stage.started/finished` 事件直接给。将来真要多版本时再加。

### A11 · 单步任务被强加一次规划调用

"读一下这个文件" 需要 1 次工具调用，但 v1.1 要走完整 Planning（一次 LLM，60s）。

部分缓解：D-PES-012 的 `rule_planner`（关键词 → 单能力）就是快路径。但那是**降级路径**（只在模型不可用时走），不是**正常快路径**。

**修**：`rule_planner` 提升为正常路径的第一跳 —— 命中规则就直接用，不调模型。V8 的 `contracts.IntentDecision` 本来就有 `single_step` / `target_tool` 两个字段（路由层已能表达"单步直达"），只是被塞在 advice 路径里一起删掉了。这样短任务 LLM 调用降到 **1 次**（只剩 Summarize），甚至 0 次（模板收口）。

### A12 · 22 天工期乐观

v1.1 说 `pipeline.py` 用约 100 行完成三段式，但 V8 的 `runner.py` 用 965 行做的事情里，有相当部分是**我仍需要的**：审批 resume 编排、预算扣减、失败分类 wiring、产物引用归并。加上 A1 的 commitment policy、A5 的 per-request world、A7 的 clarify，实际新写量估计 **1,400 → 2,200 行**，工期 **22 → 30+ 天**。

**修**：见 §5 的路线调整。

---

## 4. 修订架构 v2

### 4.1 核心变更：CommitmentPolicy（阈值承诺）

这是修 A1 的唯一正确做法 —— 不是加回 V8 的无限 repair，也不是维持"永不 replan"。

```python
# pes/commitment.py
@dataclass(frozen=True)
class CommitmentPolicy:
    repair_threshold: float = 0.30      # 损伤占比低于此 → repair
    max_revisions: int = 1              # replan 次数上限（MVP）
    max_retries_transient: int = 2

    def decide(self, failure: Failure, plan: FrozenPlan) -> Decision:
        """损伤深度 = 失效下游步数 / 总步数；并行度越高，容忍度越高。"""
        damage = len(invalidated_steps(plan, failure.step_key)) / max(1, len(plan.steps))
        parallel = max(1.0, plan.parallelism())        # 叶子层宽度
        threshold = self.repair_threshold * min(2.0, parallel)

        if failure.kind == "transient" and failure.retries < self.max_retries_transient:
            return Decision.RETRY
        if failure.kind in {"deterministic", "permission"}:
            return Decision.ABANDON if not failure.required else Decision.ESCALATE
        if damage <= threshold and self.revisions < self.max_revisions:
            return Decision.REPAIR            # 只重跑本步 + 下游
        if self.revisions < self.max_revisions:
            return Decision.REPLAN            # 整计划重写，版本 +1
        return Decision.ABANDON
```

**阈值依赖计划结构**这一点直接来自理论：

> "a fully serial plan switches to replanning at raw damage about **w times smaller** than a plan of w parallel chains"

所以 `threshold` 要乘以并行度。PES 的串行链（parallelism=1）→ 容忍度最低 → **最容易触发 replan**。这正好反过来修正了 v1.1 的错误。

**四种决策与事件**：

| 决策 | 触发 | 事件 | 计划变吗 |
|---|---|---|---|
| `RETRY` | 瞬时错误，次数未耗尽 | `failure.classified` | 否 |
| `REPAIR` | 浅损伤（≤阈值） | `plan.revised{kind:"repair", damage, invalidated[]}` | 是，局部 |
| `REPLAN` | 深损伤，且 `revisions < max` | `plan.revised{kind:"replan", version:2}` | 是，整体 |
| `ABANDON` | 确定性/权限，或预算耗尽 | `request.failed{reason}` | — |
| `ESCALATE` | 需要人 | `run.suspended` + `approval.requested` | 否 |

**关键：修订仍是可回放的。** 因为 `plan.revised` 是事件、带版本号与失效范围，回放时按事件重放即可重建——不需要重新调用模型。**"可回放"从来不要求"计划不变"，只要求"变化被记录"。** 这一点我 v1.1 理解错了。

**代价**：`plan.*` 事件从"只出现一次"变成"可出现 ≤ max_revisions+1 次"，I1 要改写（见 §4.7）。

**复用变化**：`harness/repair.py`（124 行）从"删除"变成"保留并接入 policy"；V8 `runner._invalidated_steps`（约 40 行）直接复用。**这反而比 v1.1 省工作量。**

### 4.2 能力分级：`flow` 与 `bounded`

修 A2/A3 的组合方案。

```python
@dataclass(frozen=True)
class Capability:
    ...
    paradigm: str          # "flow" | "bounded" | "rules" | "model_head"
    max_iterations: int = 1   # 仅 bounded 有意义
```

| paradigm | 执行方式 | 模型参与 | 适用 |
|---|---|---|---|
| `flow` | 确定性工具序列（严格 PES） | 无 | 稳定的业务动作（HTTP 探测、文件读写、命令执行） |
| `bounded` | **有界内循环**（ReAct，≤`max_iterations`） | 有，但收在能力内部 | 开放子任务（"在这个仓库里找到所有调用 X 的地方"） |
| `rules` | 纯规则 | 无 | 查表、格式化 |
| `model_head` | 单次模型前向 | 有，一次 | 分类、打分 |

这就是淘宝说的"**按任务匹配计算范式**"的直接实现。

**关键约束**：`bounded` 能力内部**不能改计划**（不能产生 `plan.*`），也不能无界循环（`max_iterations` 硬顶 + `timeout_s` 硬超时）。它对外表现为**一个 step**。

这样：
- 确定性主链路保持（`flow` 能力）→ 可回放、延迟可估
- 开放子任务有出路（`bounded` 能力）→ 不死在能力边界

### 4.3 Planning 双出口

```python
@dataclass(frozen=True)
class PlanningResult:
    kind: str                       # "plan" | "clarify"
    plan: PlanDraft | None = None
    clarify: ClarifyRequest | None = None   # {question, options[]}
```

- `kind == "clarify"` → `request.waiting_input` → 用户补一句 → 重新 Planning（同一 request，`clarify_rounds++`，上限 2）
- 澄清轮次计入预算，但不计入 `revisions`
- 澄清**不是**"请求内迭代"：它补的是输入，不是改计划

复用的 V8 资产：`contracts.Question`（`slot` + `text` + `options`）现成，`clarify.asked` 事件从"删除"改回"保留"。

### 4.4 契约快照进 FrozenPlan

```python
@dataclass(frozen=True)
class FrozenPlan:
    draft: PlanDraft
    steps: tuple[Step, ...]
    capability_snapshot: dict[str, Capability]   # ★ capability 定义快照
    tool_snapshot: tuple[ToolSpec, ...]          # ★ 工具合同快照（V8 已有）
    version: int                                  # 1, 2, ...（revision 递增）
    digest: str
    frozen_at: float
```

执行期校验用 `tool_snapshot` 而非实时注册表 —— 直接复用 V8 `contract_snapshot.verify_contract()`。

### 4.5 真无状态：每请求独立 fold

- `Writer` 不再持有全局 `world`，改为持有 **request-scoped `World`**（只含本 `request_id` 的事件）
- `AgentContext` 持有该 world 的句柄
- 两个并发请求的 world **不共享可变对象**

**可测**：*"请求 A 的 world 里不含请求 B 的任何 step/run 键。"* 这比 AST 扫描有效。

### 4.6 并发与取消模型（写死）

```text
进程模型：单 uvicorn 进程 + 固定线程池（max_workers = 4）
每个请求：一个 worker 线程，从头跑到 waiting_human / completed / failed
LLM 调用：httpx 同步，带 timeout；占一个 worker 线程（不占事件循环）
SQLite：每线程独立连接（WAL，单写者由 writer 的 seq CAS 保证）
取消：threading.Event，pipeline 在【每个 step 之前】与【每次 LLM 调用之前】检查
超时：budget.max_wall_s 全局 + capability.timeout_s 单步，双层
背压：线程池满 → 503 {error_code:"busy"}（MVP 不做队列）
```

**为什么不是 asyncio**：V8 的 `executor`/`sandbox` 是同步的（subprocess）。改成全异步是另一个大工程，MVP 不值得。线程池 + 同步代码是最小改动，且 `max_workers=4` 对"用户不多"足够。

### 4.7 不变量重写

| ID | v1.1 | v2（修订） | 为什么改 |
|---|---|---|---|
| **I1** | 计划不可变：`plan.frozen` 后无任何 `plan.*` | **修订有界可回放**：`plan.*` 只允许 `plan.revised`，且 `plan.frozen` + `plan.revised` 总数 ≤ `max_revisions + 1`；每次 revision 必须记录 `damage` 与 `invalidated[]` | A1 |
| **I2** | 零重规划 | **决策完备**：每个失败 step 必须有一条 `commitment.decided`，且决策 ∈ {retry, repair, replan, abandon, escalate} | A1 |
| **I3** | 阶段有序 | 不变（但允许 `clarify` 往返） | — |
| **I4** | AST 扫 `self.x =` | **world 隔离**：请求 A 的 fold 视图不含请求 B 的键；并发请求不共享可变对象 | A5 |
| **I5** | Execute 零模型调用 | **模型不参与调度**：`model.called` 在 executing 阶段只能来自 `paradigm="bounded"` 的能力内部或 `replan` 决策，且每次受 `max_iterations` 约束；**不得产生 `plan.*`**（除策略允许的 revision） | A3 |
| **I6** | 写回必达 | **条件写回**：计划含 `side_effect != none` 的能力 ⇒ 必须有 `writeback.committed`；纯读任务豁免 | A9 |
| **I7** | 能力白名单（实时注册表） | 能力白名单（**快照**）：`plan.frozen.capability_snapshot` 内的能力必须与 `tool_snapshot` 自洽 | A6 |
| **I8** | 回放保真 | 不变（含 revision 的重放） | — |
| **I9** | 结论有源 | 不变 | — |
| **I10** | 写回白名单 | 不变 | — |
| **I11**（新） | — | **有界性**：任何 `bounded` 能力内的 `model.called` 次数 ≤ 其 `max_iterations`；任何请求的 `revisions ≤ max_revisions` | A3/A1 |

从 10 条变 11 条，但**每条都比原来有信息量**：v1.1 的 I1/I2/I5 是"禁止某件事发生"（容易满足、容易误伤），v2 的对应三条是"某件事必须被记录且有界"（真正约束行为）。

### 4.8 v1.1 → v2 差异总表

| 维度 | v1.1 | v2 |
|---|---|---|
| 失败处置 | 失败即失败，无 replan | **阈值承诺**：retry / repair / replan / abandon / escalate |
| 计划 | 冻结后不可变 | 冻结 + **有界修订**（≤1 次），修订落事件可回放 |
| 执行期模型 | 零（I5 硬禁） | 允许在 `bounded` 能力内有界使用 |
| 能力矩阵 | 通用 + 限 6 个 | **`flow`/`bounded` 分级**；通用场景需另定抽象 |
| 模糊输入 | 无出口 | **Planning 双出口：Plan \| Clarify** |
| 状态 | 声称无状态 | **每请求独立 fold 视图**（真隔离） |
| 契约 | 无快照 | **FrozenPlan 内嵌 capability + tool 快照** |
| 阶段 AB | `StageBindings` + 分桶 | **砍掉**，用 `config_hash` + 阶段耗时事件 |
| 写回 | 必达 | **条件必达**（有写副作用才要求） |
| 并发 | 未定义 | **线程池 4 + 每线程连接 + Event 取消 + 503 背压** |
| 不变量 | I1–I10（禁止式） | I1–I11（记录+有界式） |
| 新写量 | ≈1,400 行 | **≈2,200 行**（多了 commitment / clarify / per-request world） |
| 工期 | 22 天 | **≈30 天**（如果走重写路线） |

---

## 5. 两种实施路线（这是最需要你拍板的）

### 路线 A：减法先行（红队推荐）

**不在 V8 外新建 `pes/` 包，而是在 V8 里做减法与加法。**

| 步骤 | 动作 | 量 |
|---|---|---|
| 1 | 删 advice 路径（`router/llm_router/propose/delivery/evidence_block`）+ 合规校验残留 | −700 行 |
| 2 | 加 `CommitmentPolicy`（阈值 retry/repair/replan/abandon），复用 `repair.py` + `_invalidated_steps` | +250 行 |
| 3 | 加 `writeback`（条件化） | +150 行 |
| 4 | 加 `stage` 标签（**派生**，不新增事件）+ 阶段耗时 | +50 行 |
| 5 | 加 per-request world（改 `writer.py`） | +80 行 |
| 6 | Planning 双出口（Clarify 复用 V8 的 `Question`/`clarify.asked`） | +200 行 |
| 7 | **不动** `session.py` / `runner.py` 的结构 | 0 |
| 8 | 定 3–5 个验收任务，跑通 | — |

**总量 ≈ +730 / −700，2 周内可跑通。** 全部 1,074 个测试里约 900 个继续有效。

**代价**：`session.py`（1,071 行）和 `runner.py`（965 行）的 God Object 结构还在，无状态化没做。**技术债明确保留，而不是假装解决。**

**收益**：两周内有一个**能跑真实任务**的东西，用它去验证能力粒度、阈值取值、并行度、clarify 必要性 —— 这些**只能实测**。

### 路线 B：重写（v1.1 原方案）

按 v2 修订后重写 `pes/`，删 5,819 行，写 2,200 行，30 天。

**收益**：结构干净，无状态彻底，没有 God Object。
**风险**：30 天里**没有任何可运行的东西**；6 个关键参数（能力粒度/阈值/并行度/写回目标/验收标准/clarify）在盲设计。

### 对比

| | 路线 A 减法 | 路线 B 重写 |
|---|---|---|
| 首次可运行 | **2 周** | 6 周 |
| 风险 | 技术债留账，但可见 | 盲设计 6 个参数 |
| 复用率 | ~85% | ~62% |
| 测试存活 | ~900 / 1074 | 另起 `tests/v9` |
| 终局 | 之后可再抽 `pes/` 包（A→B 顺序） | 一步到位，但赌设计正确 |
| 适合 | 还不知道任务长什么样 | 已经知道任务、能力集、阈值 |

### 红队的建议

**先 A 后 B，而且 B 是可选的。**

理由：A1–A7 里有一半（能力粒度、阈值、并行度、clarify 必要性、写回目标）**只有跑过真实任务才能定**。在不知道答案时重写，等于把猜测固化进架构。

而且 A 的减法做完，`runner.py` 会自然瘦下来（replan 逻辑收敛成 policy、advice 分支删掉），到那时再判断"要不要抽 `pes/` 包"是有信息的决策，而不是现在的信仰选择。

---

## 6. 需要你拍板的分叉

| # | 分叉 | 选项 | 红队倾向 |
|---|---|---|---|
| **F1** | **MVP 是通用还是选一个领域** | (a) 选领域（PES 前提成立，能力矩阵做实）<br>(b) 保通用（能力矩阵降级为可选宏，Plan 单元回退到 tool+args） | **(a)**，除非你已经有明确要解决的场景 |
| **F2** | **路线 A（减法先行）还是 B（重写）** | 见 §5 | **A**，且 B 降为可选 |
| **F3** | **replan 上限** | `max_revisions = 1`（推荐） / 2 / 不设 | **1**，实测后再调 |
| **F4** | **`bounded` 能力要不要进 MVP** | 进（A3 修得彻底，+200 行）/ 不进（先只做 `flow`，但开放子任务无处安放） | **进**，否则 A2 无解 |
| **F5** | **3–5 个验收任务** | 需要你给场景，或我按"仓库巡检 / 契约核查 / 配置修正"提三个候选 | 需要你确认 |

---

## 7. 我仍然认为对的（避免误读为全盘否定）

1. **事件溯源 + 回放** —— 这是 V8 最硬的资产，也是 PES 和 AB 的基础。v2 只是把"计划不可变"换成"变化被记录"，回放能力反而更完整。
2. **计划冻结作为稳定锚点** —— 不是"永不改"，是"改动必须是显式的、有界的、有原因的"。
3. **执行面确定性**（`flow` 能力）—— 主链路仍然可预测、可回放、延迟可估。
4. **删掉 advice 路径** —— 通用 Agent 不需要"给建议而非执行"，这部分删除是对的。
5. **无状态化的方向** —— 只是 v1.1 实现的太浅（AST 扫描），v2 用 world 隔离做实。
6. **能力矩阵作为领域预设** —— 在封闭领域成立（淘宝已经证明），只是不能当通用抽象。
7. **62% 复用** 的结论基本成立，但成分要变：`repair.py` 从删改为留，`writer.py` 从 T1 降为 T2。

**唯一被彻底否定的**，是"用一刀切的不变量去表达一个本质上需要自适应策略的决策"。这是我 v1.1 最深的错误 —— 我把一个**策略问题**当成了**纪律问题**。

---

## 附：引用

- Anthropic, *Building effective agents* — workflow（预定义代码路径）vs agent（模型自主决定控制流）的区分；"many applications should not be agentic at all"。<https://www.anthropic.com/research/building-effective-agents>
- *Scientific Reports* (2026) — Plan-and-Execute 的主导失败模式是 **plan-invalidation without revision**。 <https://www.nature.com/articles/s41598-026-72720-7>
- G. Tewari, *When AI Agents Should Repair, Replan, or Abandon: A Threshold Theory of Plan Commitment*, arXiv:2611.19663 — 无固定策略最优；最优是损伤深度阈值；**全串行计划的容忍度约为并行计划的 1/w**。 <https://arxiv.org/abs/2611.19663>
- *DynaHarness*, arXiv:2609.40306 — 关闭 replan/能力替换的静态版本是削弱基线（63.9% vs 74.0%）。 <https://arxiv.org/abs/2609.40306>
- *Planning vs Reactive Cost Frontier* — plan-then-execute 与 ReAct 的成本交叉点约在 H≈14。 <https://huggingface.co/datasets/thaki-AI/daily-paper-2026-09-26-planning-vs-reactive-cost-frontier>
- 淘宝内容生态 GrowBrain（阿里技术，2026-07）— PES 三段式、"按任务匹配计算范式"、"三个拆"。 <https://mp.weixin.qq.com/s/_BIsvH_Z9ofCmQenCfQV6Q>

---

> **实现修订（2026-12-12）**：`Capability.timeout_s` 从未被任何代码消费（执行期用的是
> `ToolSpec.timeout_s`），已从代码删除。本文中提及 `capability.timeout_s` / 单能力超时
> 的段落仅作历史设计参考；当前实现是 **`Budget.max_wall_s` 全局墙钟 + 工具级 `ToolSpec.timeout_s`**。
