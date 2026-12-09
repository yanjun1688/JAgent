# JAgent V8 → MVP PES Agent 架构（淘宝 GrowBrain PES）

> 目标：把现有 JAgent V8（`D:\Project\JAgent`，HEAD `4d7c8a3`）改造成一个 **PES（Planning + Execute + Summarize）三段式** 的最小可用架构。
> 前提：开发阶段、无用户、通用 Agent（去掉 API 测试领域）、本地单机跑通、不做微服务、不考虑高并发。
>
> **本版修正**：上一版把「PES」理解成了 LoongFlow 的 *Plan-Execute-Summarize 进化搜索*，那是另一个东西（外层 N 轮迭代 + 分数驱动的进化）。本版按**淘宝内容生态 GrowBrain** 的 PES 重写 —— 它是**单次请求内的三段式确定性编排**，目标是可控与可回放，不是优化。两者结论差别很大，上一版的进化循环、打分器、进化记忆**全部作废**。

---

## 0. 一句话结论

> **V8 的骨架本来就是 PES，只是没硬化。**
> 淘宝在生产里做的事，正好是 V9 决策的反面：**放弃 ReAct，转向 plan-first(PES)**，换来 ROI +8.67%。

| 指标 | 数值 |
|---|---|
| `harness/`（执行面）可留 | **84%**（5,868 行中留 4,929） |
| `app/`（编排面）可留 | **7%**（2,837 行中留 212） |
| 全仓净复用 | **≈57%**（19,974 行中约 11,400） |
| 需要新写 | **≈1,400 行**（AgentContext / 能力矩阵 / 三段式 Pipeline / 三级 Memory / 阶段 AB / 写回） |
| 需要**删掉** | **≈300 行**（`repair.py` 124 + `runner.py` 里约 180 行 replan 分支 —— PES 禁止执行中改计划） |
| 现有测试 | 1,156 passed / 1 skipped / 1 xfail（67s）；mypy 76 文件 clean；eval 15/15 |

**V8 的问题不是 plan-first 错了，是 plan-first 做得不够硬**：Planning 让 LLM 干了太多、Execute 允许 replan、Agent 有状态、没有能力矩阵、没有阶段边界。

---

## 1. PES 到底是什么（钉死定义）

PES = **Planning + Execute + Summarize 三段式编排**，来自淘宝内容生态团队的 GrowBrain 引擎，原文《[淘宝内容生态：GrowBrain - 淘宝Agentic内容成长引擎](https://mp.weixin.qq.com/s/_BIsvH_Z9ofCmQenCfQV6Q)》（阿里技术，2026-07）。要素：

> 把「想」和「做」在时序上分开：**Planning 先把计划定好，Execute 严格按计划走，Summarize 收口结果并写回系统。**

| 阶段 | 谁主导 | 干什么 | 不干什么 |
|---|---|---|---|
| **Planning** | 框架 + LLM 1 次 | LLM **只拆任务**：从能力矩阵里选子 Agent、定拓扑 | **不关心工具怎么调**、不生成执行细节 |
| **Execute** | **框架** | 按拓扑顺序执行，**Tool 调用完全确定性** | LLM 不参与、不重规划、不改计划 |
| **Summarize** | 框架 + LLM 1 次 | 基于执行结果做最终总结，**写回系统** | 不判定执行成败 |

### 1.1 为什么淘宝要弃 ReAct（这是 PES 的存在理由）

原文列了三条，都来自生产事故，不是理论偏好：

1. **噪声引入**：为在线稳定注入大量指导性 prompt，到小模型推理阶段反而成了噪声，LLM 无法聚焦关键信息。
2. **小模型幻觉**：Qwen3-0.6B 场景下，ReAct 循环第一次 LLM 调用经常**不返回 `function_call`**，而是直接输出格式正确、数据全假的答案（"潜力分 75 分，中等潜力"）—— `content_potential_tool` 根本没被调用。即使 prompt 里强制"必须先调工具"，仍以一定概率被忽略。**5% 幻觉率 × 每天上万请求 = 几百次假数据**，生产不可接受。
3. **循环轮数不可控**：同一输入可能走出不同工具调用路径，**没法做灰度对比和线上回放**。

根因一句话：**ReAct 里 LLM 同时承担"决策调度"和"内容生成"两个职责**，小模型看到输出 Schema 就照着编，跳过工具调用。

### 1.2 ReactAgent vs PES（原文对照表）

| 维度 | ReactAgent | PES |
|---|---|---|
| 控制权 | LLM 驱动循环，框架被动等待 | **框架控制流程**，LLM 只在特定阶段工作 |
| LLM 调用次数 | 每轮都调，N 个工具可能 2N+ 次 | **Planning 1 + Execute N + Summary 1**，完全可控 |
| 可预测性 | LLM 可能跑偏、陷入无效循环 | 任务列表确定后严格执行，不会偏离 |
| 小模型适配 | 循环中易出错、幻觉严重 | 每阶段 prompt 更聚焦，小模型也能胜任 |
| 调试成本 | 多轮交互黑盒，难定位问题出在哪一轮 | **三阶段清晰可追踪，每个任务独立记录** |
| 并发友好 | 单次请求占用长，吞吐低 | 执行阶段任务间可并行，整体时延更低 |

PES 的工程收益（原文）：**执行步骤数量固定、每步任务明确、延迟可预估、整体行为完全可控、每次请求的决策全链路可回放**，完美适配灰度实验与线上排查。

### 1.3 PES 的工程基础：三个「拆」

这三个「拆」是 PES 能成立的前提，**不是可选项**：

| # | 拆什么 | 怎么做 |
|---|---|---|
| 1 | **状态从 Agent 里拆出来** | 引入**请求级容器 `AgentContext`**（自动提取 `requestId` / `sessionId`），Agent 变成**无状态执行引擎**，请求间零干扰 |
| 2 | **Memory 从 Agent 级拆到请求级** | `MemoryManager` **三级隔离**：请求级（`requestId`，用完即释放）/ 会话级（`sessionId`，跨请求保持多轮）/ 共享级（跨 Agent 知识配置）。Redis KV 持久化，**显式管理生命周期** |
| 3 | **Skills/Tools 从构造时拆到运行时** | `SkillRegistry` + `ComponentRegistry` 全局注册中心，动态加载、线上不停机热更新；**预先指定 Skills + Tool 组合生成专业子 Agent 能力矩阵，曝光给 Planning LLM 用于任务规划**，显著减少小模型注意力稀释 |

第 3 条的后半句是 PES 的灵魂：**Planning 看到的不是工具清单，是能力矩阵**。工具细节对 LLM 不可见，所以它没法照着工具 Schema 编造。

### 1.4 在线链路（原文 §4.1）

```text
上游数据接入层   生产/内容获流后触发请求
      ↓
任务编排层       根据内容所处扶持阶段，编排不同的子 Agent 能力       ← Planning
      ↓
确定性 Agent 能力矩阵执行   潜力预估 / 流量分配 / 流量诊断 / …      ← Execute
      ↓
LLM 模型服务层    支持开源 / 自训 LLM 部署
      ↓
下游执行         触发推荐冷启链路 · 内容状态回写 · AB 数据落表 · 请求日志落盘   ← Summarize 的写回
      ↓
后验回流         曝光 / CTR / 互动反哺特征与下一轮训练
```

**关键：反馈闭环在业务层（后验回流），不在请求内。** 一次请求就是一次三段式，不迭代、不打分、不进化。别把 PES 做成进化算法。

### 1.5 五大核心设计（原文 §3）

1. **PES 三段式编排** —— 决策主链路。
2. **Agent 矩阵分工，按任务匹配计算范式** —— 潜力预估 / 流量分配 / 流量诊断各管各的，出问题能精确定位到环节和模型版本。注意"按任务匹配计算范式"：子 Agent 不一定是 LLM，可以是规则、可以是 Value Head 模型。
3. **双 Pipeline 物理隔离，能力底座共享** —— `SystemPipeline`（线上中控，批量高并发、规则驱动编排、严格 Schema、关心吞吐与 SLA）/ `ChatPipeline`（对话，自然语言、LLM 动态编排执行图、多轮上下文）；两条线共享 Agent 矩阵、Memory、Prompt 管理、Trace、AB 框架。
4. **决策可解释性白盒化** —— 思考链与决策理由是决策过程的附属产物，不需要额外解释模块。
5. **新场景快速接入** —— 配置层组合已有子 Agent + 调策略超参与 Prompt 模板；**每个阶段支持独立替换和 AB**；迭代周期周级 → 天级。

---

## 2. V8 现状 vs PES 要求

逐条对照，不粉饰。

| PES 要求 | V8 现状 | 判定 |
|---|---|---|
| Planning 只拆任务，不关心工具细节 | `llm_planner.py` + `planning/*`（1,195 行）让 LLM 产出**完整 DAG**：工具名、参数、断言全给 | ⚠️ **过度**：LLM 管太多，正是淘宝说的"职责过重" |
| Execute 按拓扑顺序执行，工具调用确定性 | `executor.py`(460) 严格按 DAG 依赖执行，每步 `step.started/finished` | ✅ **已经是** |
| Execute **严格按计划走** | 但 `repair.py`(124) + `plan.amended` + "只重跑受影响分支"（D-026/27/29） | ❌ **直接冲突**：执行中改了计划 |
| Summarize 收口 + **写回系统** | `summarize.py`(135) 只产 `Result.summary` 文本；`report.py`(87) 模板渲染 | ⚠️ **只有一半**：没有写回 |
| 无状态执行引擎 + 请求级 `AgentContext` | `session.py`(1,071) 持有 turn/slots/ladder；`wiring.py`(469) 单例装配 | ❌ **有状态** |
| Memory 三级隔离 | 只有全局 `memory.md` + 每会话历史（`session_memory.py` 是 L2 草稿→人工确认） | ❌ **无三级** |
| Skills/Tools 运行时注册、热更新 | `ToolRegistry`(762) 运行时注册 ✅；`skills.py`(229) 发现 SKILL.md ✅ | ✅ 工具级已是 |
| **专业子 Agent 能力矩阵，曝光给 Planning** | **没有 Agent 概念，只有 Tool** | ❌ **核心缺口** |
| 全链路可回放 | 事件溯源 + `fold`(758) + `ReplayModel` + `ScriptedModel` | ✅ **最大资产** |
| 每阶段独立替换 + AB | 无 stage 概念、无阶段版本号 | ❌ **缺口** |
| 三阶段清晰可追踪，每任务独立记录 | 35 种事件有，但**没有阶段边界** | ⚠️ 半 |
| 延迟可估、执行步数固定 | `Budget.max_steps=10 / max_wall_s=120` | ✅ 接近 |

### 2.1 结论：差的是「硬化」，不是「换架构」

V8 的三段式骨架**已经在**（plan → freeze → execute DAG → report）。要做的四件事：

1. **削 Planning 的自由度** —— LLM 的输出从"完整 DAG（工具+参数+断言）"降级为"任务列表（选哪些能力 + 槽位参数）"，其余由框架从能力矩阵补齐。
2. **锁 Execute** —— 删掉 replan。执行中途失败就是失败，不修改已冻结的计划。
3. **补 Summarize 的写回** —— 现在只出文本；要落业务状态表 + 共享级 memory，供下次请求读。
4. **拆状态** —— session 级状态收回 `AgentContext`，引擎无状态。

---

## 3. 一个必须指出的战略冲突

`architecture/v9/decisions.md` 的 **D-V9-017** 写着：**「ReAct 是唯一执行模型，禁止 plan-first，`plan.frozen`/`executor`/`plancheck` 词汇禁用」**。

也就是说，**V9 已经决定把 V8 的 plan-first 换成 ReAct。**

而淘宝的结论正好相反 —— 他们在生产上**放弃 ReAct、转向 plan-first(PES)**，理由是 ReAct 不可控、不可回放、小模型幻觉不可接受。

| | V9 的判断 | 淘宝的判断 |
|---|---|---|
| ReAct | ✅ 唯一执行模型，控制面薄 | ❌ 小模型幻觉、轮数不可控、不可回放 |
| Plan-first | ❌ 病毒式耦合，必须铲除 | ✅ 唯一能上生产主链路的形态 |
| 追求 | 灵活、少代码 | **可控、可回放、可灰度** |
| 证据 | 设计推演 | ROI +8.67%，生产验证 |

两个判断都自洽，差别在**目标**：V9 要的是"薄"，淘宝要的是"可控"。你的项目将来要部署成**服务端**、要求可回放、用户不多但要稳 —— 属于后者。

**所以：不要走 V9 的 ReAct 路线。** 真要参考 V9，只借它"薄控制面"的意识（Loop/Policy 代码要少），不借它的执行模型。

> 这条要落成决策记录（见 §8 R1），否则后面接手的人/AI 会按 V9 文档把 PES 的 plan 层删掉 —— V8 已经因为"文档和代码打架"演过一遍了。

---

## 4. 复用分档（按实际代码算）

行数是实际 `splitlines()` 结果，不是估算。

### T1 · 原样搬（≈5,600 行 / 28%）

完全不认识 plan/turn 词汇，直接 copy。

| 模块 | 行 | 在 PES 里的位置 |
|---|---:|---|
| `harness/registry.py` | 762 | Execute 的工具注册（= ComponentRegistry 的一半） |
| `harness/sandbox.py` | 919 | Execute 的沙箱 |
| `adapters/mcp.py` | 404 | 外部工具接入 |
| `agent/model.py` | 344 | 模型适配（含 `ReplayModel`，回放不许调真模型） |
| `config.py` | 350 | 配置外置 + `config_hash`（扩展成阶段版本号） |
| `llm_text.py` | 334 | 围栏/脱敏/JSON 解析（安全不变量） |
| `adapters/http_tools.py` | 323 | HTTP 工具 + SSRF 守卫 + 脱敏 |
| `environments.py` / `knowledge.py` / `skills.py` | 875 | 环境 / 知识 / **Skill 发现（能力矩阵的另一半）** |
| `harness/writer.py` | 272 | 唯一写入口 + 终态 CAS（Summarize 写回也走它） |
| `harness/store.py` | 217 | append-only 事件库（可回放的地基） |
| `logsupport.py` | 214 | 日志脱敏 |
| `harness/fingerprint.py` | 176 | 内容指纹（MVP 默认关） |
| `adapters/knowledge_tools.py` | 122 | 知识读取 |
| `harness/artifacts.py` | 106 | sha256 内容寻址产物 |
| `harness/contract_snapshot.py` | 106 | 工具合同快照 |
| `harness/classify.py` / `ownership.py` / `evidence.py` | 73 | 失败分类 / 归属 / 证据缺口 |

### T2 · 改接口搬（≈7,800 行 / 39%，实际存活 70–80%）

| 模块 | 行 | 要改什么 |
|---|---:|---|
| `contracts.py` | 1,073 | 事件词汇 35 → 约 20；加 `AgentContext` / `Capability` / `StageVersion` / `Writeback` |
| `harness/fold.py` | 758 | 折叠改 20 个 handler；加 `stage` 维度 |
| `harness/executor.py` | 460 | 基本留；**删掉与 repair 的耦合**，加 `stage_version` 落事件 |
| `harness/verify.py` | 212 | 原样留（4 个后置条件够用）；PES 不需要它判总分 |
| `harness/plancheck.py` | 278 | 改造成 **Planning 输出契约校验**：只接受"能力 + 参数"，不接受工具级细节 |
| `harness/human.py` | 220 | 审批对象 step → capability 调用（MVP 保留审批） |
| `harness/statemachine.py` | 81 | 状态集改三段式（见 §5.3） |
| `harness/report.py` | 87 | 从"步报告"扩成"三段式收口" |
| `harness/observability.py` | 106 | 事件名跟改 + 阶段 span |
| `api/app.py` | 819 | 路由骨架 + SSE 留；`/chat` turn 语义 → `/requests` 三段式语义 |
| `agent/planning/*` | 995 | **改动最大的一处**：输出从 DAG 降级为任务列表；`tool_selector.py` 改成 `capability_selector.py` |
| `app/facts_block.py` / `answer.py` / `outcome.py` | 212 | 事实块从"步骤"改成"能力/阶段" |
| `evaluation.py` | 1,241 | 离线评测骨架留；**它就是"AB 数据落表"的现成基础** |
| `metrics.py` / `audit.py` | 417 | 指标口径 step → stage/capability |
| `wiring.py` | 469 | 组合根；单例装配 → **请求级 context 装配** |
| `api/__main__.py` / `logsink.py` / `bootstrap.py` | 407 | 基本留 |

### T3 · 不能搬 / 重写（≈6,000 行 / 30%）

| 模块 | 行 | 为什么 |
|---|---:|---|
| `app/session.py` | 1,071 | turn 编排 + slots/ladder 状态；被 `AgentContext` + Pipeline 取代 |
| `app/runner.py` | 965 | 单轮 God Object（44 方法），且内联 repair/reconcile/approval；被三段式 Pipeline 取代 |
| `harness/tools_v6.py` | 569 | 自带重复 `ToolSpec`/`ToolEnvelope`，与 `contracts` 打架；合并进 `registry` |
| `harness/reconcile.py` | 370 | 崩溃恢复对账；MVP 不做（`fingerprint` 留但关） |
| `timeline.py` / `flow.py` / `console.py` | 1,030 | 投影绑死 plan/step 词汇，要按阶段重写 |
| `export.py` / `conversation.py` | 413 | 导出/对话投影，后置 |
| `agent/llm_router.py` / `router.py` / `propose.py` | 544 | 意图路由 + 建议合成（V8 左半）；通用 Agent 不需要 |
| `agent/summarize.py` | 135 | 改写成"收口 + 写回"的 Summarizer |
| `app/report_delivery.py` / `session_memory.py` | 324 | 投递 + L2 记忆；被新写回/三级记忆取代 |
| `app/demo.py` / `evidence_block.py` / `agent/planner.py` / `agent/delivery.py` | 409 | 无人引用 / advice 路径 / 测试替身 |
| **`harness/repair.py`** | **124** | **PES 禁止执行中改计划 → 直接删除** |

---

## 5. MVP PES 架构

### 5.1 分层

```text
┌── api/ ───────────────────────────────────────────────────┐
│  POST /requests  ·  GET /requests/{id}  ·  GET /requests/{id}/trace │
│  POST /requests/{id}/decision  ·  POST /requests/{id}/cancel        │
└──────────────────────┬───────────────────────────────────┘
┌── pes/ ── 三段式编排（新写 ≈1,100 行）────────────────────┐
│  context.py     AgentContext：请求级状态容器（无状态引擎）  │
│  pipeline.py    Stage 1 Planning → Stage 2 Execute → Stage 3 Summarize │
│  capability.py  能力矩阵：子 Agent = skill + tool 组合      │
│  memory.py      MemoryManager 三级隔离                      │
│  writeback.py   写回系统：业务状态表 + 共享级 memory        │
│  stages.py      阶段实现注册 + 版本 + AB 分流               │
└──────────────────────┬───────────────────────────────────┘
┌── agent/ ── 模型侧（改接口，净增 ≈300 行）────────────────┐
│  planner.py     只看能力矩阵 → 出任务列表（不含工具细节）   │
│  summarizer.py  执行结果 → 结论 + 理由 + 写回 payload       │
└──────────────────────┬───────────────────────────────────┘
┌── harness/ ── 执行面（原样 84%）──────────────────────────┐
│  executor · sandbox · registry · verify · artifacts        │
│  store · writer · fold · statemachine · human              │
└──────────────────────┬───────────────────────────────────┘
┌── adapters/ ── 模型 / HTTP / MCP / 知识 ───────────────────┘
```

依赖方向不变：`api → pes → agent → harness → adapters`，且 **harness 不认识上层**（V8 的红线继续成立）。

### 5.2 核心接口

**① 请求级容器（替代 session 的隐式状态）**

```python
# pes/context.py
@dataclass
class AgentContext:
    request_id: str                 # 请求唯一标识
    session_id: str | None          # 会话标识（跨请求）
    pipeline: str = "system"        # system | chat
    tenant_id: str = "default"
    stage_versions: dict[str, str] = field(default_factory=dict)
    plan: Plan | None = None
    results: dict[str, CapabilityResult] = field(default_factory=dict)
    budget: Budget = field(default_factory=Budget)
    stage: str = "created"          # 三段式游标

    def child(self, capability: str) -> "AgentContext":
        """给子 Agent 派生一个只读上下文：能力矩阵里声明的工具子集 + 自己的 memory 视图。"""
```

引擎本身**不持有任何请求状态**；每个请求进来建一个 `AgentContext`，走完即弃。

**② 能力矩阵（PES 的灵魂）**

```python
# pes/capability.py
@dataclass(frozen=True)
class Capability:
    name: str                       # "potential_score"
    description: str                # 给 Planning LLM 看的自然语言（唯一可见信息）
    agent: str                      # 所属子 Agent："potential"
    skills: tuple[str, ...]         # SkillRegistry 里的技能名
    tools: tuple[str, ...]          # ToolRegistry 里的工具子集
    paradigm: str                   # "llm" | "rules" | "http"  按任务匹配计算范式
    input_schema: dict              # 参数契约
    output_schema: dict             # 产出契约（**Planning 只看 schema，不看工具**）
    depends_on: tuple[str, ...] = ()
```

Planning LLM 收到的只有 `name / description / input_schema / output_schema / depends_on`。**工具名、参数格式、鉴权方式一律不可见** —— 这是"减少注意力稀释"和"防模型照着 Schema 编数据"的工程手段。

**③ 三段式 Pipeline（整个 MVP 的主体）**

```python
# pes/pipeline.py
class PesPipeline:
    def run(self, ctx: AgentContext, text: str) -> Outcome:
        # ── Stage 1 · Planning ───────────────────────────────
        ctx.stage = "planning"
        candidates = self.capabilities.expose()          # 能力矩阵快照
        try:
            draft = self.planner.plan(text, candidates, ctx)   # LLM 1 次：只拆任务
        except ModelUnavailable:
            draft = self.planner.degrade(text, candidates)     # 确定性兜底（见下）
        plan = self.plancheck.freeze(draft)              # 契约校验 + 冻结
        self.audit.emit("plan.frozen", plan, ctx.stage_versions["planning"])

        # ── Stage 2 · Execute ────────────────────────────────
        ctx.stage = "executing"
        for cap in topological_order(plan.tasks):        # 框架按拓扑顺序
            if self.human.needs_approval(cap):
                return self.suspend(ctx, cap)            # waiting_human，可跨进程恢复
            result = self.executor.run(cap, ctx.child(cap.name))
            ctx.results[cap.name] = result               # 失败即失败，**不改计划**

        # ── Stage 3 · Summarize ──────────────────────────────
        ctx.stage = "summarizing"
        summary = self.summarizer.summarize(ctx.results, ctx)   # LLM 1 次：收口
        self.writeback.commit(summary, ctx)              # 写回系统
        return Outcome(ctx, summary)
```

**Planning 的确定性兜底**（PES 相对 ReAct 的隐藏优势）：因为能力矩阵是预先定义的、拓扑由 `depends_on` 决定，**LLM 挂了也能按规则拼出计划**（`rule_planner`）。主链路不会因为模型不可用而断。

**④ 三级 Memory**

```python
# pes/memory.py
class MemoryManager:
    def for_request(self, ctx) -> Memory:   # requestId，用完即释放
    def for_session(self, ctx) -> Memory:   # sessionId，跨请求多轮
    def shared(self, namespace: str) -> Memory:  # 跨 Agent 知识配置，只读为主
```

本地单机用 SQLite 表 + 文件即可（不引 Redis）；接口留成 Port，将来换后端不改调用方。

**⑤ 阶段版本 + AB**

```python
@dataclass(frozen=True)
class StageBindings:
    planning:   str   # "llm" | "rules" | "llm_v2"
    execute:    str   # "topological"
    summarize:  str   # "llm" | "template"
```

每个事件都带 `stage` + `stage_version`。这样"每个阶段独立替换和 AB"是**数据能力**而不是重构：换 `summarize` 实现只改配置，两条版本的事件流可以直接对比（`evaluation.py` 的 `compare_reports` 现成）。

### 5.3 状态机（比 V8 简单）

```text
request:  created → planning ─┬→ planned → executing ─┬→ executed → summarizing → summarized
                              │                        ├→ waiting_human → executing
                              │                        ├→ failed（工具失败/预算耗尽，**不重规划**）
                              │                        └→ cancelled
                              └→ rejected（计划不合契约/无可用能力）

capability: pending → running → passed | failed | skipped      （删掉 stale：PES 不做崩溃对账）
```

硬规定（直接对应 V8 的三条死因）：

1. **计划只有一条生命周期**：`draft → checked → frozen`，**只在 `pes/pipeline.py` 冻结**。任何模块不许改已冻结的计划 —— 这是 PES 的"严格按计划走"。
2. **执行失败不改计划**。原来 `repair.py` ／ `plan.amended` ／ "只重跑受影响分支" 全删。想重来是**新请求**，不是同请求内重规划。
3. **所有转移只在 `statemachine.py` 判**，非法转移落事件。

### 5.4 事件词汇（35 → 约 20）

| 保留 | 新增（PES 关键） | 删除 |
|---|---|---|
| `request.started` / `completed` / `failed` / `cancelled` | **`stage.started` / `stage.finished`** | `turn.received` / `turn.ended` |
| `plan.proposed` / `plan.rejected` / `plan.frozen` | **`plan.degraded`**（LLM 不可用走规则编排） | `intent.routed` / `intent.confirmed` |
| `capability.started` / `finished` / `verified` | **`capability.skipped`** | `clarify.asked` / `slot.updated` |
| `artifact.written` | **`summary.rendered`** | `advice.delivered` |
| `approval.requested` / `received` / `resolved` | **`writeback.committed`** ← 写回系统 | `plan.amended`（PES 禁止） |
| `failure.classified` / `budget.consumed` / `model.called` | `context.created` | `step.fingerprinted` / `env.fingerprinted` |
| `run.suspended` / `run.resumed` | | `step.state_changed` / `step.invalidated` |

**每个事件必带**：`request_id` / `session_id` / `stage` / `stage_version`。这是"全链路可回放 + 阶段 AB"的全部实现成本 —— `store.py` 的 schema（`SCHEMA_VERSION = 3`，单表 + digest 链）**不需要迁移**，事件类型只是 `type` 字符串。

### 5.5 数据布局

```text
data/pes/
  events.db               # 复用 store.py（同一 schema）
  artifacts/              # 复用 artifacts.py（sha256 内容寻址）
  ws/<request_id>/        # 沙箱工作区
  memory/
    session/<sid>.db      # 会话级
    shared/<ns>.db        # 共享级
  writeback/              # 业务状态表（下一轮请求读这里）
```

### 5.6 为什么单机就够（正面回答"不做微服务"）

PES 一次请求就是三段式，**没有请求内循环**，所以并发只来自"多个请求同时来"，而用户不多 → 单进程 + asyncio + SQLite WAL 足够。

| 顾虑 | 现实 | 依据 |
|---|---|---|
| 写并发 | 单写入口 + seq CAS 已解决 | `writer.py` 272 行 |
| 读并发 | WAL + 独立读连接 | `store.py` |
| 多用户 | 默认串行；`tenant_id` 留字段 | 与 V9 的 D-V9-023 一致 |
| 请求隔离 | `AgentContext` 请求级容器，引擎无状态 | 本设计 §5.2 |
| 部署 | 1 个容器、1 进程、1 卷 | V8 `deploy/` 现成 |
| 长任务 | 审批挂起是持久状态，进程可销毁 | `human.py` |

不需要：消息队列、Redis（`MemoryManager` 用 SQLite 先顶上，Port 留好）、K8s、服务拆分。**将来上 Cloudflare 直接扔进一个 Cloudflare Container 跑 Docker**（FastAPI + SQLite + 本地 FS 原样成立）；Workers+Pyodide 那条路要重写全部 IO，不要走。

淘宝用 Redis + 双 Pipeline 是因为他们要扛线上中控的批量高并发；你不需要，**MVP 只需抄骨架，不需要抄规模**。

---

## 6. 落地切片（≈3 周）

| 切片 | 做什么 | 出口验收 | 天 |
|---|---|---|---|
| **S0 基线** | 冻结 V8 副本（tag）；跑通 1,156 测试作对照；建 `data/pes/` | `pytest -q` 绿 + 记录 commit/config_hash | 0.5 |
| **S1 能力矩阵** | `Capability` + `CapabilityRegistry`（组合 `ToolRegistry` + `skills.py`）；`/api/capabilities` 可列 | 3 个内置能力（http 探测 / 读文件 / 跑命令）能从注册表列出并带 schema | 3 |
| **S2 Planning 收窄** | `planner` 只看能力矩阵 → 出任务列表；`plancheck` 改契约校验；加 `rule_planner` 确定性兜底 | 同一输入两次规划出**相同任务列表**；LLM 不可用时能靠 `rule_planner` 跑通 | 4 |
| **S3 三段式 Pipeline** | `AgentContext` + 三段式 + 阶段事件 + 状态机；**删除 repair/replan** | 重放两次结果一致；执行失败时 `request.failed` 且**不产生 `plan.amended`** | 4 |
| **S4 Summarize + 写回** | `summarizer` 收口 + `writeback.commit` 落业务表/共享 memory | 第二次请求能读到第一次的写回结果 | 3 |
| **S5 阶段 AB + 报告 + UI** | `StageBindings` + `stage_version` 落事件；跨阶段 trace 报告；`ui-admin` 运行详情改"三段时间线" | 换 `summarize` 实现只改配置；两条版本事件流可对比 | 4 |

S1 和 S2 可并行（接口先定死）。S3 是决定性的：**它验收的是"PES 的不变量"，不是功能**。

---

## 7. MVP 明确不做

| 不做 | 理由 |
|---|---|
| **任何请求内迭代/进化/打分** | PES 是单次三段式；后验回流在业务层 |
| **replan / 执行中改计划** | 与"严格按计划走"直接冲突 |
| 双 Pipeline 物理隔离 | 用户不多，一个 pipeline 参数够；结构留好 |
| Redis + Memory 分布式 | 单机 SQLite + Port 足够 |
| 崩溃恢复对账（`reconcile.py`） | 开发阶段；`fingerprint` 留但默认关 |
| 全量事件溯源平台（projection/outbox） | 事件库 + fold 够 |
| 多租户 RBAC / RLS | 只留 `tenant_id` |
| 知识库 Kernel（chunk/embedding/ACL） | 知识作 Adapter |
| 多 Agent 协调 | 只留 `agent.spawn` 接口 |
| advice 路径（路由/澄清/建议/合规校验） | 通用 Agent 不需要；V8 左半 544 行整块砍 |
| V8 API/事件兼容层、数据迁移 | V8 数据只读归档 |
| 鉴权 | 继续只绑 `127.0.0.1` |

---

## 8. 风险与待拍板

### R1 · 与 V9 已锁决策正面冲突【必须先拍板】

`D-V9-017`：ReAct 是唯一执行模型，禁 plan-first。本方案是 plan-first(PES)。**两者不可共存。**

不处理会怎样：V8 的死因之一就是"文档和代码打架，后面接手的人/AI 按文档把代码删了"。V9 文档现在会主动把 PES 判成违规。

三个选项：

| 选项 | 含义 | 代价 |
|---|---|---|
| **A（推荐）** | 显式 supersede `D-V9-017`；PES 成为唯一执行模型；V9 文档整体标 `superseded`，只保留"薄控制面"的意识 | 改 6 份 V9 文档状态行 + 决策台账追加 `D-V9-024` |
| B | 保留 V9 的 ReAct 作为 `chat` pipeline，PES 作 `system` pipeline | 双模型双测试面，与 V8 死因 #4（产品摇摆）同构；MVP 不建议 |
| C | 双轨并行 | 明确重演 V8 死因，不建议 |

### 其余风险

| # | 风险 | 缓解 |
|---|---|---|
| **R2** | **删掉 replan 会让可靠性下降**（原来失败能改计划重试） | PES 的取舍就是"用可控换恢复力"：失败暴露给人/上层，由**新请求**重来。要保留"重试"，只允许**同参数重试瞬时错误**（`classify.py` 现成），不允许改计划 |
| **R3** | **Planning 收窄后表达能力下降**（LLM 不能指定工具参数细节） | 复杂参数走 `input_schema` 里的槽位 + 能力内部默认；确实需要动态参数的能力，允许 `params_from: <上游能力输出字段>` 的声明式绑定，仍然不给自由文本 |
| **R4** | 能力矩阵本身就是新的耦合点（能力爆炸后 Planning 选不对） | MVP 控制在 **6 个能力以内**；`description` 按"什么场景用它"写，不写实现；能力数量增长到 12+ 再考虑分层路由 |
| **R5** | **复用幻觉**：`contracts.py`(1,073) + `fold.py`(758) 是词汇重灾区，改它们会波及 558 个 `tests/v8` 用例 | **不改 `contracts.py`**：冻结它，`pes/` 下新建只含新词汇的子集；旧模块继续 import 旧 contracts |
| **R6** | 计划语义再次扩散（V8 死因 #3） | 硬规定：计划只在 `pes/pipeline.py` 冻结；扩展 `tests/v8_arch/test_conformance.py` 的 import 边界检查，加一条"只有 pipeline.py 能调 freeze" |
| **R7** | 无状态化不彻底，状态偷偷回到引擎 | 验收加一条：`AgentContext` 之外，`pes/` 任何模块不得持有 `self.<state>`；用一条架构测试卡住 |

### 要拍板的四个决策

| ID | 决策 | 建议 |
|---|---|---|
| **D1** | 是否 supersede `D-V9-017` | **是**（选项 A） |
| **D2** | 是否保留 replan | **不保留**（PES 的硬约束；瞬时错误允许同参数重试） |
| **D3** | 是否保留人工审批 | **保留**（`human.py` 220 行现成；写操作仍需人，PES 不豁免副作用） |
| **D4** | 事件词汇：新建 20 条子集 / 改 35 条 | **新建子集，冻结旧 contracts**（R5） |

---

## 9. 一页纸总结

```text
淘宝 PES 的三段式 = V8 的骨架
  Planning  ← V8 已有，但 LLM 干太多（要收窄到"只拆任务"）
  Execute   ← V8 已有，但允许 replan（要删掉，严格按计划）
  Summarize ← V8 只有一半（有报告，没有写回系统）

PES 的三个"拆" = V8 的缺口
  AgentContext（请求级容器）  ← 缺：session.py 1,071 行有状态
  三级 Memory                 ← 缺：只有全局 memory.md
  能力矩阵（skill+tool 组合） ← 缺：只有 ToolRegistry，没有 Agent 概念

V8 资产            19,974 行 · 1,156 测试 · 35 事件 · 33 路由
  ├─ harness/       5,868 行  →  留 84%   （执行面：沙箱/工具/产物/事件/审批）
  ├─ agent/         2,614 行  →  留 72%   （模型侧：规划/围栏）
  ├─ adapters/        860 行  →  留 100%
  ├─ api/           1,231 行  →  留骨架
  └─ app/           2,837 行  →  留 7%    ← 弃子：session + runner 必须重写

新增 ≈1,400 行    删除 ≈300 行（repair/replan）
净复用 ≈57%       工期 ≈3 周
```

**一句话**：V8 造对了引擎，造错了司机。但这次不是换个司机 —— 是**给同一个司机立规矩**：Planning 只准拆任务，Execute 只准照着做，Summarize 必须写回去，状态一律跟着请求走。**这就是那 1,400 行。**
