# JAgent 技术架构文档 · PES 三段式 Agent（MVP）

| 项 | 内容 |
|---|---|
| 文档版本 | v1.1（2026-12-09） |
| 状态 | **已评审通过（2026-12-09）** · 唯一实施依据 |
| 评审记录 | 5 个评审点全部采纳原判断；3 个开放问题定案为 **D-PES-012 / 013 / 014** |
| 范围 | **后端 only**。UI / 部署 / 鉴权 / 多租户不在本期 |
| 代码基线 | `D:\Project\JAgent`，HEAD `4d7c8a3`，19,974 行 / 76 模块 / 1,156 测试通过 |
| 取代 | `docs/jagent-v8-architecture.md`、`architecture/v9/*`（整体 superseded）、`jagent-pes-mvp.md`、`jagent-pes-backend-arch.md` |
| 决策台账 | D-PES-001 ~ D-PES-014（§2） |

**文档权威顺序**（冲突时以此为准，避免重演 V8 的"文档当事实前提"）：

```text
本文档 > 代码注释 > 其他历史文档
代码与本文档冲突：停，先改文档或记偏差，不要"以代码为准"静默漂移。
```

---

## 0. 评审结论（5 分钟版）

评审日期 2026-12-09。下列五处**全部按原判断采纳**；三个开放问题已定案（§12，D-PES-012/013/014）。

| # | 评审点 | 位置 | 结论 |
|---|---|---|---|
| **1** | **删掉 replan**（可靠性换可控性） | §5.5 / §12 R1 | ✅ 采纳。瞬时错误仍可同参数重试；语义失败如实上报。加回去会摧毁可回放与 AB |
| **2** | **能力矩阵是 LLM 的唯一可见面**（不给工具细节） | §5.2 | ✅ 采纳。防"照着 Schema 编数据"的核心手段 |
| **3** | **I5 不变量**：Execute 阶段零模型调用 | §10 | ✅ 采纳。把淘宝那句话变成可执行断言 |
| **4** | **测试不迁移**（`tests/v8` 归档只读，`tests/v9` 另起） | §12 R5 | ✅ 采纳。否则"大改"会被 1,074 个用例绑成不可能 |
| **5** | **事件词汇保留 V8 的 `run`/`step`** | §7.1 | ✅ 采纳。重命名收益为零、成本是 558 个测试 |

**一句话架构**：一次请求 = Planning（LLM 1 次，只拆任务）→ Execute（框架按拓扑执行，LLM 零参与）→ Summarize（LLM 1 次，收口并写回）。LLM 调用总数 **2**，与任务数无关。

---

## 1. 背景与目标

### 1.1 问题

JAgent V8 是一个 plan-first 的 Agent Harness（`turn → route → plan → freeze → execute DAG → verify → repair → report`），执行面（沙箱、工具、产物、事件溯源、审批）做得扎实，但编排面过重：

| 现象 | 证据 |
|---|---|
| 单轮编排 God Object | `app/runner.py` 965 行 / 44 个方法，repair + reconcile + approval 全内联 |
| 状态挂在会话单例上 | `app/session.py` 1,071 行持有 turn/slots/ladder |
| 四代"让模型判语义"全失败 | gate → regimes → slot_render → 弱断言探测，D-062 整层删除 |
| 组件从未被真正调用 | `gate.checked` 16/16 判定为 `none` |
| 产品摇摆 | 建了 API 测试产品层，HEAD 上删掉 |

V9 的结论是：放弃 plan-first，改 ReAct（`D-V9-017`）。

### 1.2 为什么不是 ReAct（本文档的核心依据）

淘宝内容生态团队 GrowBrain（[阿里技术，2026-07](https://mp.weixin.qq.com/s/_BIsvH_Z9ofCmQenCfQV6Q)）在生产上做了**反向选择**：放弃 ReAct，转向 PES。三条理由都来自事故：

1. **噪声引入** —— 为线上稳定注入的指导性 prompt，到小模型推理时反成噪声，无法聚焦。
2. **小模型幻觉** —— Qwen3-0.6B 场景下，ReAct 第一次 LLM 调用常不返回 `function_call`，直接输出格式正确、数据全假的答案。5% 幻觉率 × 每天上万请求 = 几百次假数据。
3. **不可回放** —— 同一输入可能走出不同工具路径，**没法做灰度对比和线上回放**。

根因：**ReAct 里 LLM 同时承担"决策调度"与"内容生成"两个职责**，小模型看到输出 Schema 就照着编。

PES 的解法是把"想"和"做"在时序上分开：**Planning 先定计划，Execute 严格按计划走，Summarize 收口并写回系统**。收益：执行步数固定、每步明确、延迟可估、行为可控、**每次请求全链路可回放**。生产结果 ROI **+8.67%**。

### 1.3 目标

| # | 目标 | 可验证的判据 |
|---|---|---|
| G1 | 一次请求 = 一次三段式，**请求内不迭代、不重规划** | I1 / I2 |
| G2 | Planning 只拆任务，不接触工具细节 | `plan.frozen` 里无工具名 |
| G3 | Execute 完全确定性，**LLM 零参与** | I5 |
| G4 | Summarize 收口并写回，下一轮请求可读 | I6 + `writeback` 表 |
| G5 | 引擎无状态，请求级状态全在 `AgentContext` | I4 |
| G6 | 全链路可回放，零模型调用重建轨迹 | I8 |
| G7 | 阶段可独立替换与 AB | `stage_version` 落每个事件 |

### 1.4 非目标（本期禁止）

请求内多轮迭代 / 自我评分 / 进化记忆 · replan · 双 Pipeline 物理隔离 · Redis / MQ / K8s / 服务拆分 · 多租户 RBAC · 知识库 Kernel · 多 Agent 协调 · Eval 平台 · UI · 部署 · 鉴权 · V8 数据迁移与兼容层。

> **澄清**：LoongFlow 的 "Plan-Execute-Summarize" 是**外层进化搜索**（N 轮迭代 + 分数驱动 + 进化记忆），与本文档的 PES 是**同名异物**。本文档不做任何请求内迭代。

---

## 2. 架构决策台账

| ID | 决策 | 理由 | 影响面 |
|---|---|---|---|
| **D-PES-001** | PES 三段式取代 ReAct，成为唯一执行模型；**supersede `D-V9-017`/`D-V9-018`** | 淘宝生产验证；ROI +8.67% | V9 文档整体标 superseded |
| **D-PES-002** | 保留 V8 的 `run`/`step` 事件词汇；`executor.py` 原样复用 | 淘宝夸的"每个任务独立记录"就是 step 事件；改名成本 558 测试 | 事件 35→27 |
| **D-PES-003** | **删除 repair / replan**；失败即失败，重来是新请求 | 执行中改计划摧毁可回放与阶段 AB | 删 `repair.py` + `runner.py` replan 分支 |
| **D-PES-004** | Planning 输出 `PlanDraft`（能力 + 槽位 + 依赖），不接触工具 | 淘宝根因分析：LLM 职责过重 | `planning/*` 重写 |
| **D-PES-005** | 能力矩阵是 Planning 的**唯一可见面** | 防照 Schema 编数据、减少注意力稀释 | 新增 `capability.py` |
| **D-PES-006** | `AgentContext` 请求级；引擎类不得持有请求状态 | 淘宝"三个拆"第一条 | 删 `session.py` |
| **D-PES-007** | Memory 三级；**请求级不落库** | 请求级定义即"用完即释放" | 新增 2 张表 |
| **D-PES-008** | 必须 `writeback.committed` 才能 `completed` | 没写回的 PES 等于没闭环 | 状态机约束 |
| **D-PES-009** | 每个事件带 `stage` + `stage_version` | 阶段 AB 的全部成本 | schema v4 |
| **D-PES-010** | 不做 V8 数据迁移；新库 `data/pes/`，`SCHEMA_VERSION=4` | 沿用 `D-V9-021` | 新库新目录 |
| **D-PES-011** | Planning 必须有确定性兜底 `rule_planner` | 不让 Planning 成为模型单点 | 新增 1 模块 |
| **D-PES-012** | `rule_planner` **只做"关键词 → 单能力"直达规则**，不做依赖闭包式小编排 | 兜底路径必须简单到能人工快速验证；多步兜底会引入第二套编排逻辑，与"计划只有一条生命周期"冲突 | `planner_rules.py` 作用域收敛 |
| **D-PES-013** | `Summary.reasons` **至少 1 条必须 `kind="sourced"` 且带 `ref`**；其余可 `inferred`（无 ref） | 白盒化与可用性的折中：全强制会卡死模型，全放开会出无源结论 | 新增 `Reason` 结构 + I9 |
| **D-PES-014** | `Writeback.target` **固定白名单**（`content_status` / `kv/<namespace>`），不接受自由命名 | 防写回退化成万能副作用口 | 代码判定 + DB `CHECK` + I10 |

---

## 3. 总体架构

### 3.1 分层

```text
┌─────────────────────────────────────────────────────────────┐
│ api/          10 个端点 · SSE 日志 · 无鉴权（127.0.0.1）        │
└──────────────────────────┬──────────────────────────────────┘
┌──────────────────────────▼──────────────────────────────────┐
│ pes/          编排层（新写 ≈1,100 行）                        │
│  pipeline  三段式编排 + 阶段边界                              │
│  context   AgentContext 请求级容器                            │
│  capability 能力矩阵（Planning 的唯一可见面）                  │
│  planning  PlanDraft 契约 + plancheck + 重拒                  │
│  stages    StageBindings + AB 分流                            │
│  memory    三级隔离                                          │
│  writeback 写回系统                                          │
└──────────────────────────┬──────────────────────────────────┘
┌──────────────────────────▼──────────────────────────────────┐
│ agent/        模型侧（改接口，净增 ≈300 行）                   │
│  planner        只看能力矩阵 → PlanDraft                     │
│  planner_rules  确定性兜底编排                                │
│  summarizer     执行结果 → 结论 + 理由 + 写回 payload          │
│  model          4 个 ModelPort 实现（含 ReplayModel）          │
└──────────────────────────┬──────────────────────────────────┘
┌──────────────────────────▼──────────────────────────────────┐
│ harness/      执行面（原样搬 84%）                             │
│  executor · sandbox · registry · verify · artifacts          │
│  store · writer · fold · statemachine · human · report       │
└──────────────────────────┬──────────────────────────────────┘
┌──────────────────────────▼──────────────────────────────────┐
│ adapters/     HTTP · MCP · 知识（原样 100%）                  │
└─────────────────────────────────────────────────────────────┘
```

### 3.2 组件清单与职责

| 组件 | 职责 | 不做什么 | 来源 |
|---|---|---|---|
| `pes/pipeline.py` | 三段式编排、阶段边界、**唯一冻结计划的地方** | 不做业务判断 | 新写 |
| `pes/context.py` | 请求级状态容器 | 不写事件、不判定 | 新写 |
| `pes/capability.py` | 能力定义、注册、暴露给 Planning 的投影 | 不执行 | 新写 |
| `pes/planning.py` | `PlanDraft` 契约 + 6 项确定性校验 + 3 次重拒 | 不调工具、不写事件 | 新写 |
| `pes/stages.py` | 阶段实现绑定与 AB 分流 | 不实现阶段 | 新写 |
| `pes/memory.py` | 三级记忆读写 | 不做语义检索 | 新写 |
| `pes/writeback.py` | 业务状态回写 + 共享记忆 | 不判断成败 | 新写 |
| `agent/planner.py` | LLM 拆任务 | 不指定工具 | 改自 `llm_planner` |
| `agent/planner_rules.py` | 规则拼最小计划 | 不用模型 | 新写 |
| `agent/summarizer.py` | 组织结论与理由 | **不改事实字段** | 改自 `summarize.py` |
| `harness/executor.py` | 执行单个 step（沙箱/合同/产物/绑定） | 不决定顺序、不重试上层决策 | **原样搬** |
| `harness/registry.py` | 工具注册与 spec | 不编排 | 原样搬 |
| `harness/sandbox.py` | 进程隔离、路径逃逸、环境清洗 | 不防恶意（防误操作） | 原样搬 |
| `harness/human.py` | 审批挂起/恢复、幂等 token | 不判定该不该审（由 policy 决定） | 原样搬 |
| `harness/store.py` / `writer.py` | append-only 事件库 + 唯一写入口 + digest 链 | 不做投影 | 改 schema |
| `harness/fold.py` | 事件 → 状态投影 | 不写事件 | 改词汇 |

### 3.3 依赖规则（架构测试强制）

```text
api → pes → agent → harness → adapters

禁止：
  harness 不得 import pes / agent / api        （V8 红线，继续成立）
  agent   不得 import pes / api
  pes 之外不得 import pes.pipeline.plancheck.freeze
  只有 pes/pipeline.py 允许调用 plancheck.freeze()
```

### 3.4 部署形态（本期）

单进程 `uvicorn` + SQLite(WAL) + 本地文件系统。一个容器、一个进程、一个卷。无鉴权，绑 `127.0.0.1:8021`。

**为什么单机够**：PES 一次请求就是三段式，**没有请求内循环**，并发只来自"多个请求同时来"，而用户不多。不需要 MQ / Redis / K8s。淘宝用 Redis + 双 Pipeline 是为了扛线上中控的批量高并发 —— **抄骨架，不抄规模**。

将来上 Cloudflare 直接扔进一个 Cloudflare Container 跑 Docker（FastAPI + SQLite + 本地 FS 原样成立）；Workers+Pyodide 要重写全部 IO，不走。

---

## 4. 核心概念

| 概念 | 定义 | 生命周期 |
|---|---|---|
| **Request** | 一次用户请求 = 一次三段式 | 入口到 `completed/failed/cancelled` |
| **AgentContext** | 请求级状态容器 | 随请求创建，走完即弃 |
| **Capability** | 一个可被 Planning 选中的能力 = 子 Agent 的职责单元（skills + tools + IO schema） | 长期存在，可热更新 |
| **PlanDraft** | LLM 产出的任务清单（能力 + 槽位 + 依赖） | 单次 Planning |
| **FrozenPlan** | 展开成 `Step` 并冻结的计划 | 请求内不可变 |
| **Stage** | `planning` / `executing` / `summarizing` 三段之一 | 单次、严格顺序 |
| **StageBindings** | 每阶段的实现版本（llm / rules / template） | 配置级 |
| **Step** | 展开后的一次工具调用（沿用 V8） | 请求内 |
| **Writeback** | 结论与状态回写系统 | 请求末，必达 |

**能力（Capability）与工具（Tool）的关系**：一个能力声明自己用哪些工具、哪些技能、什么 IO 契约；Planning 只看能力，Execute 才接触工具。**这是 PES 的隔离面。**

---

## 5. 模块设计

### 5.1 `pes/context.py` — AgentContext

```python
@dataclass
class AgentContext:
    request_id: str
    session_id: str
    tenant_id: str = "default"
    pipeline: str = "system"                 # system | chat
    text: str = ""
    stage: str = "created"
    stage_versions: dict[str, str] = field(default_factory=dict)
    plan: FrozenPlan | None = None
    results: dict[str, StepOutcome] = field(default_factory=dict)   # task_key → outcome
    budget: Budget = field(default_factory=Budget)
    started_at: float = 0.0

    @classmethod
    def create(cls, req: RequestSpec) -> "AgentContext": ...
    def remaining(self) -> Budget: ...
    def workspace(self) -> Path: ...          # data/pes/ws/<request_id>/
```

**无状态纪律（I4）**：`PesPipeline` / `Planning` / `Execution` / `Summarize` 的 `__init__` 只接依赖（registry / store / model / config）。**不得接 `AgentContext`，不得持有请求级字段。** 架构测试用 AST 扫 `self.x = ` 赋值，白名单只放依赖名。

### 5.2 `pes/capability.py` — 能力矩阵

```python
@dataclass(frozen=True)
class Capability:
    name: str                      # "http_probe"
    version: str                   # "1"
    description: str               # 人类可读
    when_to_use: str               # 给 Planning 的**唯一自然语言**
    paradigm: str                  # "http" | "shell" | "fs" | "llm" | "rules"
    tools: tuple[str, ...]         # ToolRegistry 工具名（对 LLM 不可见）
    skills: tuple[str, ...]        # SkillRegistry 技能名
    input_schema: dict             # LLM 只能填这些槽位
    output_schema: dict            # 下游可引用字段
    side_effect: str = "none"      # none | write | destroy
    timeout_s: float = 30.0  # 已删除：从未被消费
    enabled: bool = True
```

**规划期投影**（`expose(view="planner")`）只给四个字段：

```python
{"name": ..., "when_to_use": ..., "input_schema": ..., "output_schema": ...}
```

工具名、命令模板、鉴权方式、超时值**一律不下发**。

**存储**：`capabilities` 表（§7.2），启动时从 `data/pes/capabilities/*.toml` sync；运行时可注册，不重启。

**首批能力（MVP 限定 6 个以内）**：`http_probe` / `fs_read` / `fs_write` / `shell_exec` / `http_write` / `knowledge_read`。

### 5.3 `pes/planning.py` — 契约与校验

```python
@dataclass(frozen=True)
class TaskDraft:
    key: str                       # 本轮内唯一，"t1"
    capability: str                # 必须是 enabled 能力
    args: dict[str, Any] = field(default_factory=dict)
    depends_on: tuple[str, ...] = ()
    note: str = ""                 # 一句理由，进报告

@dataclass(frozen=True)
class PlanDraft:
    tasks: tuple[TaskDraft, ...]
    rationale: str = ""
    degraded: bool = False         # True = rule_planner 产出

@dataclass(frozen=True)
class FrozenPlan:
    draft: PlanDraft
    steps: tuple[Step, ...]        # 展开成 V8 Step
    digest: str                    # sha256(规范化 draft)，回放与 AB 的键
    frozen_at: float
```

**六项确定性校验**（不调模型）：

1. `capability` 在矩阵且 `enabled`
2. `args` 的键 ⊆ `input_schema.properties`（**多一个字段就拒**）
3. `input_schema.required` 全部有值
4. `depends_on` 全部存在且**无环**
5. `len(tasks) <= budget.max_steps`（默认 8）
6. `key` 唯一

**重试与降级链**：校验不过 → `plan.rejected` + 重问（≤3 次）→ `rule_planner` → 仍无解 → `request.failed{plan_unavailable}`。`ModelUnavailable` → 直接 `rule_planner` + `plan.degraded`。

**`rule_planner` 的作用域（D-PES-012）**：**只做"关键词 → 单能力"的直达规则**（配置形如 `when = "contains:http"` → `use = "http_probe"`），**不做依赖闭包式小编排**。

理由：兜底路径必须简单到能被人一眼验证。多步兜底等于在 LLM Planning 之外再造一套编排逻辑，两套逻辑会产生两套失败模式，且与"计划只有一条生命周期（只在 `pipeline.py` 冻结）"直接冲突。**需要多步时那是 LLM Planning 的职责，不是兜底的职责** —— 兜底只保证"模型挂了主链路还能走一步"。

**`TaskDraft` → `Step` 展开是纯函数**：`capability.tools` 决定工具，`task.args` + 能力内置默认值合成 `step.args`，`depends_on` 直接映射。**LLM 从不写 `step.tool`。**

**跨任务取值**：复用 V8 `executor.py` 已有的 `{{<step_id>.<field>}}` 绑定（`_BINDING` / `_bind_value`，executor.py:264）。LLM 写 `"url": "{{t1.data.final_url}}"` 即可。

### 5.4 `pes/pipeline.py` + `stages.py` — 三段式

```python
class PesPipeline:
    def handle(self, req: RequestSpec) -> Outcome:
        ctx = AgentContext.create(req)
        with self.stage("planning", ctx):
            ctx.plan = self.planning.run(ctx)
        with self.stage("executing", ctx):
            suspended = self.execution.run(ctx, ctx.plan)
            if suspended:
                return suspended                      # waiting_human
        with self.stage("summarizing", ctx):
            summary = self.summarize.run(ctx, ctx.plan)
            self.writeback.commit(ctx, summary)       # 失败则不 completed
        return self.finish(ctx, summary)
```

`stage()` 是上下文管理器：发 `stage.started` / `stage.finished`（带 `duration_ms`），设置 `ctx.stage` 与 `stage_version`，并校验 `statemachine` 的转移合法性。

```python
@dataclass(frozen=True)
class StageBindings:
    planning: str = "llm"          # llm | rules | llm_v2
    execute: str = "topological"   # 唯一实现
    summarize: str = "llm"         # llm | template
```

AB 分流：桶 = `sha256(request_id) % 100`，桶→版本映射在 `config/pes.toml`。**桶号在 `context.created` 落事件**，回放时可重建。

### 5.5 Execute 段 — 为什么几乎原样复用 V8

**关键事实（已核对代码）**：`harness/executor.py` **不含 repair 逻辑**，repair 在 `runner.py` 里。executor 已经具备 PES 需要的全部能力：

| executor 已有能力 | 位置 | PES 用途 |
|---|---|---|
| 按 step 执行、发 `step.started/finished` | `run_step()` executor.py:298 | "每个任务独立记录" |
| `{{step.field}}` 参数绑定 | `_bind_value` executor.py:264 | 跨能力取值，LLM 不需知道实现 |
| 工具合同快照复核 | `verify_contract` + `tool_snapshot` | 冻结后工具被换则派发即拒 |
| 幂等键 | `_idempotency_key` | 重放/恢复不重复副作用 |
| 产物落盘 + hash | `_write_artifacts` | 证据链 |
| 观测有界裁剪 | `_observations(budget=...)` | 小模型上下文控制 |
| 读回对账 | `_read_back_observation` | 防工具自报成功 |

**所以 Execute 段的改动只有三处**：

1. `topological_order(plan.steps)` 由 `pipeline.py` 决定（原来在 `runner.drive()` 里）。
2. 删掉 `runner.py` 的 replan 分支（`_apply_repair` / `_invalidated_steps` / `_handle_assertion`）。
3. `Step.on_fail` 枚举删 `repair`，只留 `retry` / `abort` / `ask_user`。

**失败处置（收敛后）**：

```text
step.finished{status:failed}
      ↓ failure.classified
瞬时（超时/5xx/限流）  → 同参数重试 ≤ transient_per_step(2)
断言（工具成功但断言不过）→ 不重试，标记该 step failed，跳过其下游
确定性（404/权限/命令不存在）→ 不重试，required 则 request.failed
预算耗尽 → request.failed{budget_exhausted}
```

> **取舍**：PES 用"可控"换"恢复力"。要重来就发**新请求**。这是 D-PES-003。

### 5.6 Summarize + 写回

```python
@dataclass(frozen=True)
class Reason:
    text: str
    kind: str                        # "sourced" | "inferred"
    ref: EvidenceRef | None = None   # kind="sourced" 时必填

@dataclass(frozen=True)
class Summary:
    conclusion: str
    reasons: tuple[Reason, ...]      # 至少 1 条 kind="sourced"（I9）
    evidence_refs: tuple[EvidenceRef, ...]   # 每条指回事件 seq 或 artifact hash
    generated_by: str                # "llm" | "template"
    writeback: Writeback | None

@dataclass(frozen=True)
class Writeback:
    request_id: str
    target: str                      # 白名单（D-PES-014）
    payload: dict[str, Any]
    committed_at: float
```

**模型职责边界**（沿用 V8 的 I3）：模型只产 `conclusion` / `reasons` 文本并**从给定集合里选** `evidence_refs`。事实字段（哪些 step 通过、错误码、预算、耗时）**一律由框架填，模型不许改**。模型不可用或解析失败 → 模板兜底（`report.py`），落 `summary.rendered{generated_by:"template"}`。

**结论有源（D-PES-013）**：`reasons` **至少 1 条必须 `kind="sourced"`，且 `ref` 指向本次已通过 step 的事件 seq 或 artifact hash**；其余可为 `kind="inferred"`（`ref=None`）。校验不过 → 视为模型输出不合格，重试 1 次，仍不过则降级模板（并在 `summary.rendered` 里标 `fallback_reason`）。由 I9 测试卡住。

**写回白名单（D-PES-014）**：`Writeback.target` 只接受 `content_status` 或 `kv/<namespace>`，**不接受自由命名** —— 避免写回退化成万能副作用口。代码里判一次，DB 层再加一道 `CHECK`，并由 I10 兜底。

**写回两类，都必须在 `completed` 之前完成**：

1. 业务状态回写 → `writeback` 表（下一次请求可读，对应淘宝的"内容状态回写"）
2. 共享级记忆 → `mem_shared` 表（对应"跨 Agent 共享知识配置"）

写回失败 → `request.failed{writeback_failed}`。**不允许"报告出了但没写回"**（D-PES-008）。

### 5.7 `pes/memory.py` — 三级隔离

| 级别 | 键 | 生命周期 | 存储 |
|---|---|---|---|
| 请求级 | `request_id` | 用完即释放 | **进程内 dict，不落库** |
| 会话级 | `session_id` | 跨请求保持多轮上下文 | `mem_session` 表 |
| 共享级 | `namespace` | 跨 Agent 知识配置 | `mem_shared` 表 |

接口留成 Port（`MemoryPort`），后端可换（SQLite → Redis → KV）。**MVP 不引 Redis。**

---

## 6. 关键流程

### 6.1 正常路径

```text
POST /requests
  │
  ├─ context.created                    AgentContext 建立
  ├─ stage.started{planning}
  │    capabilities.expose()            能力矩阵（4 字段投影）
  │    model.called{stage:planning}     LLM 1 次 → PlanDraft
  │    plancheck                        6 项校验
  │    plan.frozen                      FrozenPlan（digest 可复现）
  ├─ stage.finished{planning, dur}
  │
  ├─ stage.started{executing}
  │    for step in topological_order:   框架决定顺序
  │      step.started
  │      Executor.run_step              沙箱 · 合同快照 · 产物 · 绑定
  │      step.finished
  │      step.verified                  代码判定（4 个后置条件）
  │    （全程零 model.called）          ← I5
  ├─ stage.finished{executing, dur}
  │
  ├─ stage.started{summarizing}
  │    model.called{stage:summarizing}  LLM 1 次 → 结论 + 理由
  │    summary.rendered
  │    writeback.committed              ← I6
  ├─ stage.finished{summarizing, dur}
  │
  └─ request.completed
```

### 6.2 审批挂起与恢复

```text
executing
  │ step 命中 policy → approval.requested{approval_id, payload_hash, ttl}
  │ run.suspended
  └ 返回 {status: "waiting_human"}       进程可销毁

POST /requests/{id}/decision {approval_id, decision, delta?}
  │ approval.received
  │ run.resumed
  │ 重放事件 → 回到挂起点（**计划已在事件里，不重算**）
  │ 校验 payload_hash 一致（防"批准的是 A、执行的是 B"）
  └ executing 续跑 → … → completed
```

**PES 的恢复比 V8 简单**：因为不 replan，恢复就是"从挂起点继续按原计划走"。

### 6.3 失败路径（不含 replan）

```text
step 失败
  ├ 瞬时  → 同参数重试 ≤2 → 仍失败 → 标记 failed
  ├ 断言  → 标记 failed，跳过下游（skipped）
  └ 确定性 → required ? request.failed : 继续
预算耗尽 → request.failed{budget_exhausted}
Planning 无解 → request.failed{plan_unavailable}
写回失败 → request.failed{writeback_failed}

任何路径都不会产生 plan.amended        ← I1 / I2
```

### 6.4 模型不可用降级

```text
Planning:  ModelUnavailable → rule_planner → plan.degraded{reason}
Summarize: ModelUnavailable / 解析失败 → 模板 → summary.rendered{template}
```

**主链路不因模型不可用而断** —— 这是 PES 相对 ReAct 的隐藏可用性优势：能力矩阵预定义、拓扑由 `depends_on` 决定，Planning 本来就不该是模型单点。

---

## 7. 数据架构

### 7.1 事件模型（27 = 保留 21 + 新增 6）

**保留（21）**

```text
plan.proposed  plan.rejected  plan.frozen
step.started  step.finished  step.verified
artifact.written  failure.classified  budget.consumed
approval.requested  approval.received  approval.resolved
run.suspended  run.resumed  run.transition_rejected
run.started  run.completed  run.failed  run.cancelled
report.rendered  model.called
```

`run.*` 语义即 `request.*`，**不改名**（D-PES-002）。

**新增（6）**

| 事件 | 谁写 | 载荷 | 用途 |
|---|---|---|---|
| `context.created` | Pipeline | `request_id, session_id, pipeline, tenant_id, stage_versions, ab_bucket` | 回放起点 |
| `stage.started` | Pipeline | `stage, stage_version, at` | 阶段边界 |
| `stage.finished` | Pipeline | `stage, stage_version, duration_ms, ok` | 延迟可估 |
| `plan.degraded` | Planning | `reason, rule_version` | 降级留痕 |
| `summary.rendered` | Summarize | `generated_by, chars, evidence_seqs[], sourced_count, inferred_count, fallback_reason` | 收口产物 + I9 依据 |
| `writeback.committed` | Writeback | `target, payload_digest, committed_at` | **I6 依据** |

**删除（14，2026-12-13 B 级清理）**

```text
turn.received  intent.routed  intent.confirmed  slot.updated  turn.ended
advice.delivered  memory.proposed  memory.resolved
plan.amended            ← PES 禁止
step.state_changed  step.fingerprinted  step.invalidated
env.fingerprinted  report.rendered
```

> `clarify.asked` 仍在用（澄清流程），不在此列。

### 7.2 存储 schema

```sql
-- 事件（append-only，schema v4）
CREATE TABLE events (
  seq INTEGER PRIMARY KEY AUTOINCREMENT,
  event_id TEXT NOT NULL UNIQUE,
  type TEXT NOT NULL,
  payload TEXT NOT NULL,
  request_id TEXT NOT NULL,                 -- ★ 新增
  session_id TEXT NOT NULL,
  step_id TEXT,
  stage TEXT NOT NULL DEFAULT '',           -- ★ 新增
  stage_version TEXT NOT NULL DEFAULT '',   -- ★ 新增
  at REAL NOT NULL,
  schema_version INTEGER NOT NULL DEFAULT 4,
  digest TEXT NOT NULL
);
CREATE INDEX idx_events_request ON events(request_id, seq);
CREATE INDEX idx_events_session ON events(session_id, seq);

-- 能力矩阵（热更新）
CREATE TABLE capabilities (
  name TEXT PRIMARY KEY, version TEXT NOT NULL, spec TEXT NOT NULL,
  enabled INTEGER NOT NULL DEFAULT 1, updated_at REAL NOT NULL
);

-- 会话级记忆
CREATE TABLE mem_session (
  session_id TEXT NOT NULL, key TEXT NOT NULL, value TEXT NOT NULL,
  updated_at REAL NOT NULL, PRIMARY KEY(session_id, key)
);

-- 共享级记忆
CREATE TABLE mem_shared (
  namespace TEXT NOT NULL, key TEXT NOT NULL, value TEXT NOT NULL,
  updated_at REAL NOT NULL, PRIMARY KEY(namespace, key)
);

-- 写回（target 白名单，D-PES-014）
CREATE TABLE writeback (
  request_id TEXT NOT NULL, target TEXT NOT NULL,
  payload TEXT NOT NULL, committed_at REAL NOT NULL,
  PRIMARY KEY(request_id, target),
  CHECK (target = 'content_status' OR target LIKE 'kv/%')
);
```

**不变量保留**：append-only（只有 `append`/`read`，无 update/delete）· 单写入口 · `expected_seq` CAS · digest 链（断则 `TamperedHistoryError`）· WAL · 独立读连接。

```text
data/pes/
  events.db              # SQLite WAL
  artifacts/             # sha256 内容寻址
  ws/<request_id>/       # 沙箱工作区
  capabilities/*.toml    # 能力定义源（启动 sync 进表）
```

### 7.3 回放语义（I8）

- 只读 `events` + `artifacts`，**不调用任何模型**（`ReplayModel` 会直接抛）。
- 同一事件流重放两次 → `GET /requests/{id}` 与 `/trace` 逐字节相同。
- `stage_version` 与 `ab_bucket` 都在事件里，所以"当时是哪套实现跑的"永远可查。
- 恢复 = 重放 + 从挂起点续跑，**不重算计划**。

### 7.4 阶段 AB

```text
桶 = sha256(request_id) % 100
config/pes.toml [stages.ab]: { "0-9": "llm_v2", ... }
```

- 桶号落 `context.created`，请求级确定性、可复现。
- 两条版本的事件流用 `evaluation.py` 的 `compare_reports` 对比（该模块的打分骨架保留，check 实现换 PES 词汇）。
- 指标口径从 `step` 改为 `stage`（`metrics.py`）：各阶段耗时、模型调用次数、失败分类分布、写回成功率。

---

## 8. 接口设计

| 方法 | 路径 | 请求 | 响应 |
|---|---|---|---|
| POST | `/requests` | `{text, session_id?, pipeline?, tenant_id?}` | `{request_id, status, stage}`（同步跑完或 `waiting_human`） |
| GET | `/requests/{id}` | — | 状态 + 三段式进度 + 结论 + 每步结果 + 预算 |
| GET | `/requests/{id}/trace` | — | 阶段/步骤时间线（人看） |
| GET | `/requests/{id}/events` | — | 原始事件（回放/排查） |
| POST | `/requests/{id}/decision` | `{approval_id, decision, delta?}` | 恢复后的状态 |
| POST | `/requests/{id}/cancel` | `{reason?}` | 状态 |
| GET | `/capabilities` | `?view=human\|planner` | 能力矩阵（planner 视图只 4 字段） |
| GET | `/sessions/{id}/memory` | — | 会话级记忆 |
| GET | `/healthz` | — | `{ok, version, config_hash}` |
| GET | `/logs/stream` | — | SSE 日志 |

错误约定沿用 V8：统一 `{error_code, message, request_id}`；`error_code` 取自 `ToolSpec.error_codes` 或框架码（`plan_unavailable` / `budget_exhausted` / `writeback_failed` / `policy_denied`）。

---

## 9. 非功能设计

| 属性 | 设计 | 度量 |
|---|---|---|
| **可回放** | 事件溯源 + digest 链 + `ReplayModel` | 重放两次逐字节一致（I8） |
| **可替换** | `StageBindings` + `stage_version` 落事件 | 换实现只改配置 |
| **可 AB** | 桶 = `sha256(request_id)%100`，桶号落事件 | 两版事件流可对比 |
| **无状态** | 请求级状态全在 `AgentContext` | AST 测试（I4） |
| **确定性** | Execute 零模型调用；计划不可变 | I1 / I2 / I5 |
| **延迟可估** | LLM 固定 2 次；步数上限 8；每步 `timeout_s` | `stage.finished.duration_ms` |
| **安全** | 沙箱（防误操作）· 网络默认关 · Secret 只存引用 · 审批展示脱敏 · 工具输出视为不可信数据（围栏） | 沿用 V8 全部约束 |
| **可观测** | 每阶段 span 结构（S1 不接后端）· 事件即审计 · 日志脱敏 | `metrics.py` 口径 |
| **可靠性** | 瞬时重试 ≤2 · 审批可跨进程恢复 · 终态 CAS · 写回必达 | I6 |

---

## 10. 不变量与验收

| ID | 不变量 | 测法 |
|---|---|---|
| **I1** | **计划不可变**：`plan.frozen` 后事件流不得出现任何 `plan.*` | 扫事件流断言只出现一次 |
| **I2** | **零重规划**：`request.failed` 后不得再有 `step.started` | 同上 |
| **I3** | **阶段有序**：stage 事件严格 `planning → executing → summarizing`，各一次且成对 | 状态机断言 |
| **I4** | **引擎无状态**：`pes/` 服务类无请求级实例字段 | AST 扫 `self.x =`，白名单只放依赖 |
| **I5** | **模型不碰执行**：`model.called` 的 `stage` ∈ `{planning, summarizing}` | 扫事件流，`executing` 出现即失败 |
| **I6** | **写回必达**：`request.completed` 前必有 `writeback.committed` | 顺序断言 |
| **I7** | **能力白名单**：`plan.frozen` 每个 task.capability 都在注册表且 enabled | 与 `capabilities` 表比对 |
| **I8** | **回放保真**：重放两次 `/{id}` 与 `/trace` 逐字节相同，零模型调用 | `ReplayModel` 跑两遍 |
| **I9** | **结论有源**：`summary.rendered.sourced_count >= 1`，且每条 `kind="sourced"` 的 `ref` 指向本次**已通过** step 的事件 seq / artifact hash | 解析 summary 载荷，比对 `step.verified{passed}` 集合 |
| **I10** | **写回白名单**：每条 `writeback.committed.target` ∈ `{content_status, kv/*}` | 扫事件流 + DB `CHECK` |

> **I5 是这个架构的灵魂。** 它把淘宝那句"Execute 阶段 LLM 不参与"变成可执行断言。任何"顺手让模型在执行里判断一下"的改动都会被这条测试拦下。
>
> I1/I2 把"删掉 replan"锁死；I6 把"写回"变成硬前置；I9 把"结论必须有据"变成硬前置；I10 把写回面收在白名单里。
>
> 这 10 条承接 V8 的 11 条不变量机制（`scripts/check_invariants.py`），内容按 PES 重写。

---

## 11. 实施计划

| 切片 | 内容 | 验收 | 天 |
|---|---|---|---|
| **S0 骨架** | `jagent/pes/` 包；`store.py` schema v4；搬 `writer/fold` 骨架；手写一条 3 事件流 | `pytest` 绿；fold 重建出 `request_id/stage` | 2 |
| **S1 能力矩阵** | `Capability` + `capabilities` 表 + TOML sync + `GET /capabilities`；3 个能力 | planner 视图只回 4 字段，无工具名 | 3 |
| **S2 Planning** | `PlanDraft` + 6 项校验 + 重拒 + `rule_planner`（**单能力直达**）+ `plan.degraded` | 同输入两次规划 `FrozenPlan.digest` 相同；LLM 不可用靠 rules 跑通 | 4 |
| **S3 Execute** | 搬 `executor/verify/registry/sandbox/artifacts/human`；拓扑 + 绑定 + 审批恢复；**确认无 repair** | 注入失败后事件流**无** `plan.amended`；kill 后 resume 续跑 | 4 |
| **S4 Summarize + 写回** | `summarizer` + `Reason.kind` + `writeback`（白名单）+ `writeback.committed` | 第二次请求读到第一次写回；**I6 / I9 / I10 通过** | 3 |
| **S5 记忆 + 阶段 AB** | 三级 Memory + `StageBindings` + `stage_version` 落事件 | 换 `summarize=template` 只改配置；两版流可对比 | 3 |
| **S6 API + 不变量** | 10 个端点 + **I1–I10** 测试 + 回放测试 | I1–I10 全绿 | 3 |

**总 ≈22 天。** S1/S2 可并行（接口先定死）。**S3 是决定性切片** —— 它验收的是不变量，不是功能。

**每个切片的 DoD**：代码 + 类型 + 测试 + 事件可回放 + 文档更新 + 决策记录，缺一不算完成。

### 11.1 复用统计

| 动作 | 行数 | 占比 |
|---|---:|---:|
| 原样搬（T1） | 6,272 | 32% |
| 改接口（T2） | 7,295 | 38% |
| 删 / 重写（T3） | 5,819 | 30% |
| **净复用** | **≈12,100** | **62%** |
| **新写** | **≈1,400** | 6 个新模块 |

---

## 12. 风险与已定决议

| # | 风险 | 缓解 | 是否需要你决定 |
|---|---|---|---|
| **R1** | 删 replan 后可靠性下降 | 瞬时错误仍可同参数重试；语义失败如实上报。若 MVP 失败率过高，**把能力拆细**，不要加回 replan | 已定（D-PES-003），实施中复盘 |
| **R2** | `PlanDraft` 表达能力弱于自由 DAG | `{{cap.field}}` 绑定 + 能力内置默认参数覆盖绝大多数场景；需要动态值就新增 capability | 实施中观察 |
| **R3** | 能力矩阵膨胀后 Planning 选不对 | MVP 限 6 个能力；`when_to_use` 写场景不写实现；超 12 个再做分层路由 | 否 |
| **R4** | 无状态化不彻底，状态回流引擎 | I4 AST 测试硬卡；review 拒绝 `self.ctx` | 否 |
| **R5** | `contracts.py` 改动波及 1,074 个 `tests/v8` | **测试不迁移**：`tests/v8` 归档只读，`tests/v9` 另起 | 已定（评审点 4 采纳） |
| **R6** | AB 桶分配不确定导致不可复现 | 桶 = `sha256(request_id)%100`，桶号落 `context.created` | 否 |
| **R7** | 3 周估不出来（V8 历史每片都膨胀） | 每片先写接口 + 测试骨架；S3 超 6 天则砍 S5 的 AB（保三段式） | 否 |

### 原开放问题 → 已定决议（2026-12-09 评审）

| 问题 | 决议 | 决策号 | 落到哪 |
|---|---|---|---|
| `rule_planner` 的规则粒度 | **只做"关键词 → 单能力"直达规则**，不做依赖闭包式小编排 | **D-PES-012** | §5.3 · S2 |
| `evidence_refs` 的强制度 | **至少 1 条 `kind="sourced"` 且有 ref**；其余可 `inferred`（无 ref） | **D-PES-013** | §5.6 · I9 · S4 |
| `writeback.target` 是否可配置 | **固定白名单**：`content_status` / `kv/<namespace>` | **D-PES-014** | §5.6 · §7.2 CHECK · I10 · S4 |

三条都做成了**可测不变量/约束**，不是口头约定：

- D-PES-012 是**作用域收缩**，由 code review 卡（`planner_rules.py` 里不允许出现跨能力依赖解析）。
- D-PES-013 → **I9**：`summary.rendered.sourced_count >= 1`，且 sourced 的 `ref` 必须指向已通过 step。
- D-PES-014 → **I10** + DB `CHECK`：写回面收在白名单里，代码和数据库两道。

---

## 附录 A · 术语

| 术语 | 含义 |
|---|---|
| PES | Planning + Execute + Summarize 三段式编排（本文档的 PES，非 LoongFlow 的进化搜索） |
| Capability | 能力矩阵项 = 子 Agent 的职责单元；Planning 的唯一可见面 |
| PlanDraft | LLM 产出的任务清单，不含工具细节 |
| FrozenPlan | 展开为 Step 后冻结的不可变计划 |
| Stage | planning / executing / summarizing |
| StageBindings | 各阶段的实现版本（llm / rules / template） |
| Writeback | 结论与状态回写系统；`target` 限白名单（D-PES-014） |
| Reason | 结论里的一条理由；`kind` ∈ `sourced` / `inferred`（D-PES-013） |
| rule_planner | Planning 的确定性兜底，只做"关键词 → 单能力"（D-PES-012） |
| I1–I10 | 架构不变量（§10） |

## 附录 B · 与 V8 / V9 的关系

| | V8 | V9（被 supersede） | 本文档 |
|---|---|---|---|
| 执行模型 | plan-first 单轮 | ReAct 循环 | **PES 三段式** |
| LLM 调用 | 每步都可能 | 每轮 2N+ | **固定 2 次** |
| 计划可变 | ✅ repair/replan | 无计划 | ❌ 冻结后不可变 |
| 状态位置 | `session.py` 单例 | Run 上下文 | **`AgentContext` 请求级** |
| 可回放 | ✅ 事件溯源 | 保留事件库 | ✅ 强化为 I8 |
| 阶段 AB | 无 | 无 | ✅ `stage_version` |
| 状态 | 停止 | superseded | **实施中** |

## 附录 C · 复用文件清单

**原样搬（6,272 行）**：`harness/{registry 762, sandbox 919, executor 460, verify 212, artifacts 106, contract_snapshot 106, writer 272, human 220, classify 24, ownership 21, fingerprint 176}` · `agent/model 344` · `config 350` · `llm_text 334` · `logsupport 214` · `evidence 28` · `adapters/{http_tools 323, mcp 404, knowledge_tools 122}` · `skills 229` · `environments 353` · `knowledge 293`

**改接口（7,295 行）**：`contracts 1073` · `fold 758` · `store 217` · `statemachine 81` · `plancheck 278` · `report 87` · `observability 106` · `api/{app 819, __main__ 186, logsink 192, bootstrap 29}` · `wiring 469` · `agent/planning/* 995` · `summarize→summarizer 135` · `metrics 195` · `audit 222` · `facts_block 142` · `answer 44` · `outcome 26` · `evaluation 1241`

**删（5,819 行）**：`app/{session 1071, runner 965, session_memory 153, report_delivery 171, demo 162, evidence_block 103}` · `harness/{repair 124, tools_v6 569, reconcile 370}` · `timeline 388` · `flow 432` · `console 210` · `conversation 73` · `export 340` · `agent/{llm_router 222, router 33, propose 289, delivery 101, planner 43}`

---

**评审通过后第一件事**：S0 + S1 —— 把 `pes/` 包骨架、schema v4、`Capability` 与 3 个内置能力写出来。那部分写完就能验证架构是否站得住，再往下投 S2/S3 的时间才有意义。

---

> **实现修订（2026-12-12）**：`Capability.timeout_s` 从未被任何代码消费（执行期用的是
> `ToolSpec.timeout_s`），已从代码删除。本文中提及 `capability.timeout_s` / 单能力超时
> 的段落仅作历史设计参考；当前实现是 **`Budget.max_wall_s` 全局墙钟 + 工具级 `ToolSpec.timeout_s`**。
