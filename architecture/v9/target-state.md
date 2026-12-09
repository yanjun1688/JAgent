# JAgent V9 · Agent Platform Architecture（Target State）

> **Status: TARGET STATE / REFERENCE ONLY.** 这不是当前实现规格，也不是 S1 任务书。
> **当前实现架构：** [`lite.md`](lite.md) + [`s1.md`](s1.md) + [`decisions.md`](decisions.md)。
> **V8/V9 关系：** 已由 [`decisions.md`](decisions.md) 的 **D-V9-016** 锁定为 **V8 停止、V9 单轨替换**；V8 代码只做分档复用（D-V9-018），不做兼容/迁移。
> **S1 范围：** 通用 ReAct Harness + `generic` profile；**不含 API Test App**（D-V9-019）。本文档中的 App/多 Agent/知识库均为目标态参考，不是 S1 任务。
> **入口：** [`README.md`](README.md)。
> **用途：** 讨论 1–3 年目标态、模块边界和长期演进；AI 不得按本文档的 “Phase 1” 直接开工。
> 版本：0.1（target-state）· 读者：架构评审 / 高级工程师
> 关联：[`../../docs/Agent Roadmap/`](../../docs/Agent%20Roadmap/)（哲学与模式）、[`../../docs/jagent-v8-constitution.md`](../../docs/jagent-v8-constitution.md)（V8 约束，V9 不再照搬）

---

## 0. 目标态摘要（不是 S1）

> 下表描述 V9 的长期目标，不是当前 S1 范围；S1 以 [`s1.md`](s1.md) 为准。

| 决策 | 目标态结论 |
|---|---|
| V8 与 V9 关系 | 同仓替换，不做双跑、不做兼容层 |
| 数据迁移 | 不做；V9 新 schema，V8 数据归档只读 |
| 租户模型 | 目标态多租户单组织；S1 单租户 + tenant 预留 |
| 目标态范围 | Agent Loop + 工具网关 + Artifact/审批 + Sandbox + 知识库 + 多 Agent + Eval + 可选 Profile（S1 不含 API Test App） |
| 事件模型 | 目标态 Run/Iteration/Tool/Approval/Artifact 事件 + 读模型；Trace 独立；S1 用事件库 + fold + artifact（D-V9-020） |
| V8 API/UI/事件格式 | 不兼容，允许破坏式重构 |


### 0.1 与 V8 宪法、Roadmap 的关系

- **Roadmap 是哲学/教材，不是规范**；V9 遵循 Roadmap 07（控制面/执行面）、08（按需多 Agent）、03（ReAct）、04（工具网关）、10（状态）、11（错误）、12（护栏）、14（可观测）、15（评测）、16（AgentOps）。
- **V8 宪法是 V8 的规范，不是 V9 的规范**。V8 §0/§3 的“不是多 Agent 平台、不是知识库、不做 Handoff、plan-first 唯一”与 V9 的定位直接冲突；V9 明确取代这些非目标，不做“表面 V8、实际 V9”的静默漂移。
- V9 必须有一份新的 `docs/jagent-v9-constitution.md`（Phase 0 第一批产出），把 §2.2 的不变量和本文件的非目标写成可审计条款；V8 宪法归档为历史。
- V8 数据不迁移；V8 只读归档，作为行为参考和回归对照。


---

## 1. 背景与目标

### 1.1 为什么需要 V9

V8 是一个**单 Agent、plan-first、面向可判定执行**的 Harness：

```text
Router → Planner → Executor → Verifier → Reporter
```

它在“有明确完成态、步骤可预先冻结”的任务上很强，但面对通用 Agent 平台时出现结构性限制：

- 执行路线被 plan-first 锁死，无法按领域选择 ReAct / Workflow / Code-Agent；
- 领域能力（API 测试、coding、ops、PM）无法以插件方式接入；
- 没有多 Agent、知识库、租户、评测的统一模型；
- 事件、产物、审批、策略耦合在单一执行器上，平台化会分叉。

V9 的目标不是“把 V8 加几张表”，而是把系统拆成：

> **Kernel（控制面）+ Runtime（执行面）+ Capability Pack（能力面）+ Gateway（边界面）**

### 1.2 目标

1. **通用平台**：同一套内核承载 API 测试、coding、ops、PM 等能力。
2. **控制面/执行面分离**：Kernel 管生命周期、策略、审批、产物、评测；Runtime 管“怎么跑”。
3. **ReAct 优先**：LLM 在运行时选择工具、计划、修正；plan-first 只是一种可选 Runtime。
4. **多 Agent 按需**：支持 parent/child、handoff、agents-as-tools，但默认单 Agent。
5. **知识库一等**：来源、快照、检索、引用、权限、版本。
6. **可审计**：事件真相、不可变产物、独立 Trace、可重放。
7. **可评测**：每个能力包自带 eval；支持 pass^k、mutation、轨迹评估。
8. **可运营**：多租户单组织、预算、配额、沙箱、发布/回滚。
9. **可维护**：清晰边界、依赖倒置、小接口、无循环依赖、可独立测试。
10. **可演进**：二/三阶段只加模块或 Runtime，不改 Kernel 语义。

### 1.3 非目标

- 不做多组织树 / 计费 / 套餐（多租户单组织）。
- 不做“模型 judge 签发通过”。
- 不承诺“语义正确”；只承诺执行、合同、证据、评测可核对。
- 不做 V8 兼容层；不迁移 V8 数据。
- 不做任意第三方代码市场（Phase 3 再议）。
- 不做微服务优先；Phase 1 是模块化单体 + Worker。

### 1.4 成功标准

| 标准 | 验证 |
|---|---|
| 加一个 Capability Pack 不改 Kernel | 第二个 Pack 的 diff 只落在 `packs/` 与配置 |
| 加一个 Runtime 不改 Kernel | Runtime SPI 合约测试通过 |
| 同一个 Run 可零模型重放 | 事件重放投影一致 |
| 任何外部副作用可追溯 | 每次 ToolCall 有 policy/approval/trace |
| 知识回答可引用 | 每个知识片段有 source/version/score |
| 多 Agent 可审计 | parent/root run、handoff、权限、产物齐全 |
| 能力可评测 | 每个 Pack 有 eval suite，CI 可跑离线部分 |

---

## 2. 架构哲学与不变量

### 2.1 与 Roadmap 的对应

| Roadmap | 哲学 | V9 落地 |
|---|---|---|
| 03 | 思考-行动-观察循环 | `AgentLoopRuntime` + `run_iteration` |
| 04 | 工具系统 / MCP / 工具网关 | `ToolGateway` + `tool_definition` |
| 05 | 记忆架构 | `Knowledge` + `Memory` + `ContextBuilder` |
| 06 | 多种 Harness 架构 | `Runtime SPI`：AgentLoop / ToolDag / Workflow / Conversation |
| 07 | 控制平面 / 执行平面 | `kernel/` vs `runtime/` |
| 08 | 单 Agent vs 多 Agent | `AgentCoordinator`，默认单 Agent，按条件拆分 |
| 09 | 上下文管理 | `ContextBuilder` + 预算 + 引用 |
| 10 | 状态管理 / 检查点 | 事件溯源 + `checkpoint` |
| 11 | 错误分类 / 重试 | `FailureClassifier` + 错误分类 |
| 12 | 安全三层 Guardrails | Policy / Approval / Sandbox / Secret |
| 13 | 验证循环 | 断言/评测/产物；**不做 LLM judge** |
| 14 | 可观测性 | OTel Trace + ModelCall + Audit |
| 15 | 评估体系 | `Eval` + pass^k + mutation |
| 16 | AgentOps / 多租户 | Tenant / Budget / Job / Worker |
| 17 | Meta-Harness | Pack/Agent 版本化，配置即数据 |
| 18 | 模型-Harness 共进化 | ModelGateway + 可替换 Runtime/Pack |

### 2.2 V9 不变量

| # | 不变量 | 机械检查 |
|---|---|---|
| **I1** | **事件是领域状态真相**：append-only；状态由投影得出；终态不可改写 | 重放测试；终态改写测试 |
| **I2** | **Kernel 不含模型**：`kernel/` 不 import 任何模型 SDK | import-linter / grep |
| **I3** | **事实与解读分家**：事实由代码/事件写；模型文本不参与判定 | Report 类型检查；检查不读自然语言 |
| **I4** | **Kernel 不含领域规则**：API 测试/coding/ops/PM 语义只在 Pack/Artifact | `kernel/` 无领域词 |
| **I5** | **副作用只在 Tool Gateway**：网络、文件、命令、写操作都经工具 | 代码审查 + 依赖规则 |
| **I6** | **旋钮是数据**：Agent/Pack/Tool/Policy 版本化；Run 记 manifest | `run.manifest_json` |
| **I7** | **演化不自动合入**：模型/运行时变更需人批；无自动 promote | 无 auto-promote 路径 |
| **I8** | **事实与措辞分家**：执行事实与模型叙述分开 | Report schema |
| **I9** | **Guide 必须配 Sensor 或显式登记**：prompt 约束有确定性检查或登记无 sensor | 约束台账 |
| **I10** | **完成只可核对**：`run.completed` 只表示执行完成；测试/任务结论必须由断言/评测给出 | 报告字段分离 |
| **I11** | **租户隔离**：所有数据、对象、Trace、Secret 带 tenant 作用域 | RLS / 集成测试 |
| **I12** | **Runtime 契约统一**：所有 Runtime 走 SPI，不绕 Policy/Event/Artifact | Runtime 合约测试 |
| **I13** | **零模型重放**：同一事件流重放结果一致，不调用模型 | replay 测试 |
| **I14** | **Secret 不落真相**：prompt/事件/产物/trace 只出现引用或脱敏值 | secret scan |

### 2.3 设计原则

1. **控制面与执行面分离**：Kernel 不执行工具；Runtime 不做策略。
2. **领域中立**：Kernel 不认识 pytest/OpenAPI/订单；它们属于 Pack/Artifact。
3. **契约优先**：Runtime/Tool/Model/Knowledge/Eval 都是显式接口。
4. **依赖倒置**：Kernel 依赖 Port；Adapter 实现 Port。
5. **Fail-closed**：未知工具、未知策略、缺证据、缺租户 → 拒绝，不猜。
6. **单一事实源**：事件、Artifact、PolicyDecision 各自只有一处真相。
7. **不可变**：Artifact 版本、事件、PolicyDecision 不可改；修订产生新版本。
8. **按需拆分**：单 Agent 优先；多 Agent 只在上下文/工具/并行/跨会话需要时拆。
9. **可替换**：Runtime、Model、Knowledge Backend、Sandbox、Policy Engine 都可替换。
10. **先模块化单体**：Phase 1 不引入微服务；用清晰模块边界保留拆分可能。

---

## 3. 总体架构

### 3.1 分层

```text
┌─────────────────────────────────────────────────────────────┐
│ Experience：HTTP API / Web UI / SSE / CLI / Chat            │
├─────────────────────────────────────────────────────────────┤
│ Capability：api-test / coding / ops / pm（Pack）             │
├─────────────────────────────────────────────────────────────┤
│ Control Plane（Kernel）                                     │
│ Tenant / Identity / Task / Run / Event / Artifact /         │
│ Approval / Policy / Secret / Knowledge / Eval / Scheduling  │
├─────────────────────────────────────────────────────────────┤
│ Execution Plane（Runtime）                                  │
│ AgentLoop / ToolDag / Workflow / Conversation / Coordinator │
├─────────────────────────────────────────────────────────────┤
│ Gateways：Tool / Model / Knowledge / Sandbox                │
├─────────────────────────────────────────────────────────────┤
│ Infrastructure：Postgres / Object Store / Queue / OTel      │
└─────────────────────────────────────────────────────────────┘
```

### 3.2 控制面 vs 执行面

**Kernel 负责：**

- 谁能运行、运行什么、预算多少；
- Run 生命周期、事件、投影；
- 审批、策略、Secret、租户隔离；
- Artifact 元数据、Review、Evaluator；
- 知识来源与快照；
- 观测、审计、配额。

**Runtime 负责：**

- 如何思考、如何选工具、如何循环；
- 如何组织多 Agent；
- 如何编译测试、写代码、执行 workflow；
- 如何消费 Knowledge/Context；
- 如何产出 Artifact。

**Runtime 不得：**

- 自己实现审批/策略；
- 自己写数据库/事件；
- 自己定义 Secret；
- 自己判定测试通过；
- 绕过 Tool Gateway 直接访问外部系统。

### 3.3 依赖规则

```text
api/        → packs/ → runtime/ → kernel/ → ports/
adapters/   → ports/
kernel/     → ports/ (only)
runtime/    → kernel API + ports
packs/      → runtime SDK + kernel SDK
```

硬规则：

- `kernel/` 不得 import `runtime/`、`packs/`、`adapters/`、模型 SDK；
- `runtime/` 不得 import `packs/`；
- `packs/` 不得 import 其他 Pack；
- `adapters/` 只实现 Port，不被 Kernel 直接 import；
- 用 `import-linter` 固化。

### 3.4 部署

Phase 1：**模块化单体 + 独立 Worker**

```text
api process
  ├─ HTTP/SSE
  ├─ Kernel services
  └─ Scheduler
worker process
  ├─ Runtime
  ├─ Tool Gateway
  ├─ Sandbox
  └─ Model Gateway
Postgres / Object Store / OTel / Queue
```

- API 进程只做入站、查询、审批、SSE；
- Worker 拉取 Job、执行 Runtime；
- 同一个代码库，两个 entrypoint；
- Phase 2 可按 Runtime 拆 Worker 池；Phase 3 再考虑服务化。

### 3.5 模块所有权与阶段演进矩阵

每个模块必须有 owner、稳定契约、Phase 2/3 的演进路径；没有演进路径的模块视为过度设计。

| 模块 | Phase 1 | Phase 2 | Phase 3 | 稳定契约 | 主要维护风险 |
|---|---|---|---|---|---|
| `kernel/tenancy` | tenant/user/RBAC 单组织 | team/project scope | SSO/SCIM/多 IdP | `IdentityPort` | 权限模型膨胀 |
| `kernel/task` | session/task/message | 多渠道接入 | 跨设备/跨会话 | `TaskService` | 会话状态耦合 |
| `kernel/run` | run/iteration/checkpoint | 长任务/恢复 | 分布式 run | `RunService` | 状态机漂移 |
| `kernel/event` | Postgres 事件+投影+outbox | 分区/归档 | 事件总线 | `EventStore` | schema 演化 |
| `kernel/artifact` | 内容寻址/版本/review | 保留策略/法务 hold | 跨区域复制 | `ArtifactStore` | 大对象/权限 |
| `kernel/approval` | 审批请求/决定 | 审批策略模板 | 外部审批系统 | `ApprovalService` | 幂等/过期 |
| `kernel/policy` | 进程内策略 | OPA/Cedar | 策略市场 | `PolicyPort` | 绕过/性能 |
| `kernel/secret` | 环境变量引用 | Vault/KMS | HSM/轮换 | `SecretPort` | 泄露/轮换 |
| `kernel/knowledge` | 来源/分块/全文检索/快照 | 混合检索/重排 | 图谱/多模态 | `KnowledgePort` | 质量/ACL |
| `kernel/eval` | 离线 suite/runner | 在线/pass^k/mutation | canary/自动回归 | `EvalPort` | oracle 漂移 |
| `kernel/scheduling` | job lease/budget | 优先级/配额 | 自动扩缩 | `JobQueue` | 租约/重复执行 |
| `runtime/agent_loop` | ReAct 默认 | reflection/memory | meta-harness | `Runtime` | 循环/成本 |
| `runtime/code_agent` | API test/coding 代码执行 | patch/CI | 多语言 | `Runtime` | 沙箱/代码安全 |
| `runtime/tool_dag` | 确定性 DAG（V8 遗产） | workflow 化 | 分布式 DAG | `Runtime` | 计划僵化 |
| `runtime/workflow` | — | ops/runbook | 审批编排 | `Runtime` | 节点膨胀 |
| `runtime/conversation` | — | PM/知识问答 | 多模态 | `Runtime` | 检索质量 |
| `runtime/coordinator` | parent/child + agents-as-tools | handoff/并行 | worktree/市场 | `Coordinator` | 上下文/权限 |
| `gateway/tools` | 内置工具 + 校验 | MCP/插件 | 工具市场 | `ToolGateway` | schema/权限 |
| `gateway/model` | 单模型 + Port | 路由/降级 | 多模型共进化 | `ModelGateway` | 成本/漂移 |
| `gateway/knowledge` | ingestion/检索 | 混合检索 | 图谱 | `KnowledgePort` | 索引一致性 |
| `gateway/sandbox` | 进程 + 资源限制 | 容器 | microVM | `SandboxPort` | 逃逸/资源 |
| `packs/api_test` | OpenAPI + pytest + 沙箱 | 负向/幂等/全链路 | 测试市场 | `PackManifest` | 断言质量 |
| `packs/coding` | — | repo/patch/test | 多语言/CI | `PackManifest` | 代码安全 |
| `packs/ops` | — | 诊断/变更/审批 | 自动化运维 | `PackManifest` | 生产风险 |
| `packs/pm` | — | 需求/文档/分析 | 多角色协作 | `PackManifest` | 知识质量 |
| `api/http` | V9 API/SSE | 多租户管理 | 开放平台 | OpenAPI | 版本兼容 |
| `api/ui` | 任务/时间线/审批 | 角色视图 | 市场/运营台 | API | 前端耦合 |

**演进规则：**

- Phase 2/3 的模块不得要求 Kernel 改语义；只能新增 Port/Adapter 或新 Runtime。
- 每个模块的 Phase 2/3 变更必须写 ADR，并在 `docs/jagent-v9-deviations.md` 登记。
- 没有 owner 的模块不得进入 Phase 1。

### 3.6 核心 Ports

| Port | 归属 | 职责 | Phase 1 Adapter |
|---|---|---|---|
| `IdentityPort` | Kernel | 认证、角色、ACL | Postgres |
| `TaskPort` | Kernel | Session/Task/Message | Postgres |
| `RunPort` | Kernel | Run/Iteration/Checkpoint | Postgres + Event |
| `EventStore` | Kernel | append/replay/outbox | Postgres |
| `ArtifactStore` | Kernel | create/version/review | 本地 FS → S3 |
| `ApprovalPort` | Kernel | request/resolve | Postgres + API |
| `PolicyPort` | Kernel | evaluate/decide | 进程内 |
| `SecretPort` | Kernel | ref/resolve | env/Vault |
| `KnowledgePort` | Kernel | source/snapshot/search | Postgres FTS |
| `MemoryPort` | Kernel | 会话/任务/组织记忆 | Postgres |
| `EvalPort` | Kernel | suite/run/result | Postgres |
| `Runtime` | Execution | start/resume/cancel | AgentLoop/CodeAgent/ToolDag |
| `ToolGateway` | Execution | schema/policy/approval/execute | 内置工具 |
| `ModelGateway` | Execution | call/route/usage | Provider Adapter |
| `SandboxPort` | Execution | workspace/exec/cleanup | 进程/容器 |
| `ContextBuilder` | Execution | 上下文/预算/引用 | 规则实现 |

Port 合约测试是 Phase 1 的硬门禁：**没有合约测试的 Port 不允许接第二个 Adapter。**

### 3.7 技术选型（Phase 1）

| 层 | 选择 | 理由 | Phase 2/3 |
|---|---|---|---|
| 语言 | Python 3.12 | 与现有工具/生态一致；类型/dataclass/Pydantic | 保持 |
| API | FastAPI/Starlette | 现有栈；SSE/OpenAPI | 保持 |
| DB | PostgreSQL 16 + SQLAlchemy 2 + Alembic | 事务/RLS/JSONB/分区 | 读写分离/分区 |
| 事件 | Postgres `event` 表 + outbox | 简单、可重放；Phase 1 不引入 Kafka | 事件总线 |
| 对象存储 | 本地 FS → S3/MinIO | Artifact 内容大 | 跨区域 |
| 队列 | Postgres job + lease | 无额外依赖；可恢复 | Redis/NATS/SQS |
| Trace | OpenTelemetry | Roadmap 14；高基数不落事件 | Tempo/Collector |
| 知识 | Postgres FTS → pgvector | 先简单检索，再向量 | 外部向量库/重排 |
| 沙箱 | 进程 + 资源限制 | Phase 1 快速；明确不防恶意 | 容器/microVM |
| Policy | 进程内 + Port | Phase 1 简单；可替换 | OPA/Cedar |
| Secret | env/Vault Adapter | 不落事件 | KMS/HSM |
| UI | React/TypeScript | 现有 UI 资产 | 角色视图 |

**不选**：Phase 1 不引入 Kafka、K8s Operator、微服务、独立图数据库、LLM-as-Judge。
这些不是永远不做，而是没有 Phase 1 的验证就不引入。




---

## 4. 包结构

```text
jagent/
  kernel/
    tenancy/        tenant, user, membership, role
    task/           task, session, message
    run/            run, iteration, checkpoint, state machine
    event/          event store, projections, outbox
    artifact/       artifact, version, review, link
    approval/       approval request/decision
    policy/         policy decision, capability scope
    secret/         secret ref, grant
    knowledge/      source, chunk, snapshot, retrieval port
    eval/           suite, case, run, result
    scheduling/     job, lease, budget, quota
    observability/  model usage, audit, timeline
  runtime/
    spi/            Runtime, RuntimeContext, signals
    agent_loop/     ReAct loop
    code_agent/     code/test generation + sandbox execution
    tool_dag/       deterministic DAG runtime（V8 遗产）
    workflow/       ops/runbook runtime
    conversation/   PM/Q&A runtime
    coordinator/    multi-agent
    context/        ContextBuilder（检索 + 预算 + 引用）
  gateway/
    tools/          registry, policy, approval, execute, redact
    model/          routing, providers, usage, structured output
    knowledge/      ingestion, retrieval, citation
    sandbox/        workspace, container, network
  packs/
    api_test/
    coding/
    ops/
    pm/
  adapters/
    db/ blob/ queue/ otel/ llm/ mcp/
  api/
    http/ sse/ auth/
  bootstrap/        composition root, config
  tests/
```

---

## 5. Kernel 模块

### 5.1 Tenancy / Identity / RBAC

**职责**

- Tenant 隔离；单组织；用户、成员、角色。
- Role：`owner` / `admin` / `developer` / `operator` / `viewer`。
- Capability scope：某角色可运行哪些 Pack、哪些环境、哪些工具。

**不负责**

- 具体业务权限（订单/商品）；
- 模型提示词。

**接口**

```python
class IdentityService(Protocol):
    def authenticate(self, token: str) -> Principal: ...
    def authorize(self, principal: Principal, action: Action, resource: Resource) -> Decision: ...
```

**数据**

- `tenant(id, slug, name, status, data_region)`
- `user(id, tenant_id, email, status)`
- `membership(id, tenant_id, user_id, role)`
- `role` 可以是枚举表；权限用 `policy_decision` + RBAC。

**失败模式**

- 未知 tenant → 404；
- 无权限 → 403 + audit；
- 跨租户访问 → 403 + security audit。

**测试**

- RLS 集成测试；
- 跨租户对象访问；
- 角色矩阵表驱动测试。

**二/三阶段**

- Phase 2：团队/项目 scope；
- Phase 3：SSO/SCIM、外部 IdP。

---

### 5.2 Task / Session / Message

**职责**

- Session：对话容器；
- Task：一个工作单元（用户意图 + capability）；
- Message：用户/助手/系统消息；
- Task 与 Run 1:N（可重试）。

**不负责**

- 执行循环；
- 模型上下文构建（ContextBuilder 在 Runtime/Gateway）。

**数据**

- `session(id, tenant_id, user_id, agent_version_id, channel, title, status)`
- `message(id, session_id, role, content_ref, content_text, tokens, redaction, run_id)`
- `task(id, session_id, intent, capability_id, status, priority, created_by)`

**状态**

```text
Task: draft → ready → running → waiting_human → completed
                                  ↘ failed / cancelled
```

---

### 5.3 Run / Iteration / Checkpoint

**职责**

- Run：一次执行（root/subagent）；
- Iteration：一次 ReAct 循环（reason → act → observe）；
- Checkpoint：可恢复状态；
- 状态机与并发控制。

**数据**

```sql
run(
  id uuid pk,
  tenant_id uuid not null,
  task_id uuid not null,
  agent_version_id uuid not null,
  capability_id uuid not null,
  runtime text not null,
  parent_run_id uuid null,
  root_run_id uuid null,
  status text not null,
  attempt int not null default 1,
  trace_id text,
  manifest_json jsonb not null,
  failure_class text,
  started_at timestamptz,
  finished_at timestamptz,
  cost_usd numeric
)
```

**状态**

```text
Run: queued → running → waiting_human → completed
                ↘ failed / cancelled
```

**不变量**

- 终态不可改写；
- 子 Run 必须有 parent/root；
- 每个 Run 必须有 manifest；
- `completed` 只表示执行完成，不表示任务成功。

---

### 5.4 Event Store / Projections / Outbox

**职责**

- append-only 事件；
- 事件 → 读模型投影；
- 事务外发（outbox）；
- 重放/审计。

**事件表**

```sql
event(
  event_id uuid pk,
  tenant_id uuid not null,
  aggregate_type text not null,
  aggregate_id uuid not null,
  seq bigint not null,
  type text not null,
  payload_json jsonb not null,
  metadata_json jsonb not null,
  schema_version int not null,
  actor_type text,
  actor_id uuid,
  correlation_id uuid,
  causation_id uuid,
  occurred_at timestamptz not null
)
```

唯一：`(aggregate_id, seq)`；索引：`(tenant_id, aggregate_type, aggregate_id, seq)`、`(tenant_id, type, occurred_at)`。

**写路径**

```python
def append(command: Command, expected_version: int) -> list[Event]:
    with db.transaction():
        events = decide(command, current_state)
        for e in events:
            insert_event(e, expected_seq=next_seq)
        outbox.add(events)
    return events
```

**投影**

- `run` / `iteration` / `tool_call` 等表是投影；
- 投影可重建；
- 读模型不反向写事件。

**不变量**

- 事件不可改；
- 每个状态变化必须有事件；
- 投影失败可重放；
- trace 不是事件替代品。

---

### 5.5 Artifact Store

**职责**

- 统一产物：代码、测试、报告、diff、文档、trace、日志；
- 内容寻址、版本、Review、Provenance；
- 大内容进对象存储。

**数据**

```sql
artifact(id, tenant_id, run_id, type, name, state, current_version_id, provenance_json, created_by, created_at)
artifact_version(id, artifact_id, version, blob_uri, sha256, size, media_type, created_at)
artifact_review(id, artifact_version_id, reviewer_id, decision, comment, created_at)
artifact_link(id, from_artifact_id, to_artifact_id, relation)
```

**类型**

`plan / code_patch / test_suite / test_report / http_trace / document / diff / dataset / log / eval_report`

**状态**

```text
draft → in_review → approved / rejected → superseded
```

**接口**

```python
class ArtifactStore(Protocol):
    def create(self, meta: ArtifactMeta, content: bytes) -> Artifact: ...
    def new_version(self, artifact_id: str, content: bytes, provenance: dict) -> ArtifactVersion: ...
    def review(self, version_id: str, decision: ReviewDecision) -> None: ...
```

**失败模式**

- 内容 hash 不匹配 → 拒绝；
- 跨租户引用 → 拒绝；
- 未 review 的产物不得进入审批/发布。

---

### 5.6 Approval / Policy / Secret

**职责**

- Policy：动作是否允许；
- Approval：需要人批的动作；
- Secret：只存引用，不存值；
- 所有副作用前执行。

**数据**

```sql
approval_request(
  id, tenant_id, run_id, iteration_id, tool_call_id,
  target_type, target_id, capability_id,
  action, resource, scope_json, risk,
  status, requested_by, expires_at
)
approval_decision(id, request_id, decision, actor_id, comment, decided_at, signature)
policy_decision(
  id, tenant_id, run_id, tool_call_id,
  subject, action, resource, decision,
  obligations_json, policy_version, reason, created_at
)
secret_ref(id, tenant_id, name, provider, scope, status)
secret_grant(id, secret_id, subject_type, subject_id, expires_at)
```

**决策流程**

```python
def authorize(ctx, action):
    policy = policy_engine.evaluate(ctx, action)
    record_policy(policy)
    if policy.decision == "deny":
        raise PolicyDenied(policy)
    if policy.requires_approval:
        request = approval.request(ctx, action, policy)
        return WaitForApproval(request)
    return Allow(policy)
```

**不变量**

- 无 PolicyDecision 不执行副作用；
- 无审批不执行高风险动作；
- Secret 值不进事件/prompt/artifact/trace；
- 审批 token 幂等。

---

### 5.7 Knowledge / Memory

**职责**

- Knowledge Source：OpenAPI、docs、repo、runbook、标准；
- Ingestion：解析、分块、索引、版本；
- Retrieval：按 ACL、tenant、snapshot 检索；
- Citation：每个片段可追溯；
- Memory：会话/任务/组织记忆，明确来源与置信度。

**数据**

```sql
knowledge_source(id, tenant_id, type, uri, version, hash, acl, status)
knowledge_chunk(id, source_id, content, embedding vector, metadata)
knowledge_snapshot(id, tenant_id, label, source_versions_json, created_at)
memory_item(id, tenant_id, scope_type, scope_id, key, value, source, confidence, expires_at)
```

**检索接口**

```python
class KnowledgePort(Protocol):
    def snapshot(self, tenant_id: str, source_ids: list[str]) -> KnowledgeSnapshot: ...
    def search(self, query: str, snapshot_id: str, acl: Acl) -> list[Chunk]: ...
```

**规则**

- 回答必须带 citation；
- 检索结果标记为“不可信数据”，不得当指令；
- 模型摘要不得替代原文；
- 记忆写入需确认/来源；
- 不把 memory 当事实，需当前证据复核。

**二/三阶段**

- Phase 2：混合检索（BM25 + vector）、重排、跨源；
- Phase 3：知识图谱/多模态，但保持 citation。

---

### 5.8 Eval

**职责**

- 每个 Pack 的评测集；
- 离线/在线、pass^k、mutation、轨迹评估；
- 模型/版本/策略对比。

**数据**

```sql
eval_suite(id, tenant_id, capability_id, key, version, config_json)
eval_case(id, suite_id, name, input_json, expected_json, checks_json)
eval_run(id, suite_id, agent_version_id, model, status, started_at, finished_at)
eval_result(id, eval_run_id, case_id, verdict, score, checks_json, trace_id, artifact_id)
```

**规则**

- 判定确定性；
- 不用 LLM judge 签发；
- 报告带 model/agent/pack/policy 指纹；
- 失败样本可回放。

---

### 5.9 Scheduling / Budget / Audit

- `job(run_id, status, lease_until, worker_id, attempts)`：Worker 租约；
- `budget(tenant, scope, limit, used, period)`：Token/成本/时间；
- `usage`：模型调用聚合；
- `audit_log`：安全审计，append-only；
- `outbox`：事件外发。

---

## 6. 执行平面

### 6.1 Runtime SPI

```python
@dataclass(frozen=True)
class RuntimeContext:
    run: Run
    task: Task
    principal: Principal
    agent_version: AgentVersion
    capability: CapabilityPack
    messages: list[Message]
    memory: MemoryPort
    context: ContextBuilder
    tools: ToolGateway
    model: ModelGateway
    knowledge: KnowledgePort
    artifacts: ArtifactStore
    events: EventSink
    sandbox: SandboxPort
    budget: Budget
    signal: Signal

class Runtime(Protocol):
    async def start(self, ctx: RuntimeContext) -> None: ...
    async def resume(self, ctx: RuntimeContext, signal: Signal) -> None: ...
    async def cancel(self, ctx: RuntimeContext, reason: str) -> None: ...
```

- Runtime 不直接写 DB；通过 `EventSink`/`ArtifactStore`/`ToolGateway`。
- Runtime 不直接调用模型 SDK；通过 `ModelGateway`。
- Runtime 必须处理取消、预算、审批中断。

### 6.2 AgentLoopRuntime（默认）

```python
async def run(ctx):
    for step in range(ctx.budget.max_iterations):
        ctx.check_cancelled()
        context = await ctx.context.build(ctx, mode="agent")
        reply = await ctx.model.call(
            messages=context.messages,
            tools=ctx.tools.descriptors(scope=ctx.capability.tool_scope),
            response_format=ToolCallOrFinal,
        )
        ctx.events.emit("model.called", reply.usage)
        if not reply.tool_calls:
            ctx.artifacts.create("final_answer", reply.text)
            ctx.events.emit("run.completed", {"artifact": "final_answer"})
            return
        calls = []
        for call in reply.tool_calls:
            result = await ctx.tools.execute(call)
            if result.pending_approval:
                ctx.events.emit("run.waiting_human", result.approval_id)
                return
            calls.append(result)
        for result in calls:
            ctx.events.emit("observation.recorded", result)
    ctx.events.emit("run.failed", "max_iterations")
```

**终止条件**

- final answer；
- max iterations / budget；
- approval required；
- user cancel；
- unrecoverable error。

**错误分类**

- `transient`：超时/429/5xx → 有限重试；
- `contract`：schema/参数/工具合同 → 不重试，记录；
- `permission`：策略拒绝 → 人；
- `environment`：网络/服务不可用 → 人/重试；
- `assertion`：断言失败 → 结果，不重试；
- `plan`：计划/推理错误 → 有界 replan。

### 6.3 ToolDagRuntime

> **目标态讨论，S1 不实现。** S1 的唯一执行模型是 ReAct（D-V9-017）；本节只在长期演进中讨论确定性工作流。

用于确定性工具 DAG / ops 场景：

- Planner 产出 DAG；
- 每步工具/合同/依赖；
- Executor 执行；
- 失败分类 → repair/approval；
- 复用 V8 的 Plan/Executor 思想，但不再作为平台唯一 Runtime。

### 6.4 WorkflowRuntime

用于运维 runbook / 审批流程：

```python
async def run(ctx):
    for node in ctx.workflow.nodes:
        if node.type == "human":
            await ctx.tools.execute(ToolCall(name="human.approve", args={"node": node.id}))
        elif node.type == "tool":
            await ctx.tools.execute(node.call)
        elif node.type == "branch":
            ...
```

- 确定性节点、显式审批、可恢复；
- 不依赖模型做判定。

### 6.5 ConversationRuntime

用于 PM/知识问答：

- 检索知识 → 组装上下文 → 回答；
- 不需要工具时直接回答；
- 需要动作时切换到 AgentLoop/ToolDag；
- 所有引用可追溯。

### 6.6 CodeAgentRuntime

用于 API Test / Coding：代码是产物，执行在沙箱。

```python
async def run(ctx):
    workspace = ctx.sandbox.create_workspace(ctx.run.id)
    for step in range(ctx.budget.max_iterations):
        context = await ctx.context.build(ctx, mode="code", workspace=workspace)
        reply = await ctx.model.call(context, tools=ctx.tools.descriptors())
        if not reply.tool_calls:
            break
        for call in reply.tool_calls:
            result = await ctx.tools.execute(call)
            ctx.events.emit("observation.recorded", result)
    report = await ctx.sandbox.run("pytest", workspace)
    ctx.artifacts.create("test_report", report)
```

特点：

- 代码、diff、测试报告都是 Artifact；
- 不新增测试核心表；
- 断言由 pytest/标准库给出；
- 失败时修代码，不改 oracle。

> 工具调用先做 `preflight`（schema/policy/approval），有审批则整批挂起，避免“一半已执行、一半等审批”的部分副作用；批准后再执行。


### 6.7 AgentCoordinator（多 Agent）

```python
async def spawn(ctx, role, task, tools_scope):
    # agent.spawn 是 Tool Gateway 的工具：权限/审批/预算统一走管线
    result = await ctx.tools.execute(
        ToolCall(name="agent.spawn", args={"role": role, "task": task, "tools_scope": tools_scope})
    )
    return result.child_run
```

模式：

- **Agents-as-Tools**：父 Agent 调用子 Agent 作为工具，父保留控制权（默认）。
- **Handoff**：控制权转移，必须显式传递状态/产物。
- **Fork/Worktree**：Phase 2 再考虑；Phase 1 用独立 Run + Artifact。

规则：

- 子 Agent 权限 ≤ 父权限；
- 子 Agent 独立预算；
- 共享只能通过 Artifact/显式 message；
- 默认单 Agent；满足 Roadmap 08 的条件才拆。

`agent_message`：

```sql
agent_message(
  id uuid pk, tenant_id uuid,
  from_run_id uuid, to_run_id uuid,
  type text,             -- handoff / result / question
  content_ref text,      -- artifact 或 message
  created_at timestamptz
)
```

- 不共享可变上下文/内存；
- 传递必须是显式 Artifact 或 message；
- 失败/取消要回传父 Run。


---

### 6.8 ContextBuilder

**职责**

- 组装模型上下文：系统提示 + 任务 + 最近消息 + 记忆 + 知识片段 + 工具描述；
- 规则化预算裁剪，不做模型摘要；
- 给知识/工具内容打“不可信数据”围栏；
- 生成 citation 引用。

**不负责**

- 判定内容真假；
- 改写用户输入；
- 用模型压缩上下文。

```python
async def build(ctx, *, mode: str, workspace=None) -> Context:
    chunks = await ctx.knowledge.search(
        query=ctx.task.intent,
        snapshot=ctx.run.manifest.knowledge_snapshot,
        acl=ctx.principal.acl,
    )
    return Context(
        system=ctx.capability.system_prompt(ctx.agent_version),
        task=ctx.task.intent,
        recent=rule_trim(ctx.messages, ctx.budget.context_chars),
        memory=label_untrusted(ctx.memory.read(ctx.task.id)),
        knowledge=[cite(c) for c in chunks],
        tools=ctx.tools.descriptors(ctx.capability.tool_scope),
        workspace=workspace if mode == "code" else None,
    )
```

**失败模式**

- 超预算：按优先级裁剪，保留 citation；
- 无 ACL：拒绝检索；
- 无 citation：回答标记“未引用知识”。

**测试**

- 上下文快照；
- 预算边界；
- 引用完整性；
- 注入围栏。

**二/三阶段**

- Phase 2：重排、混合检索、分层摘要（规则）；
- Phase 3：多模态/图谱上下文。

### 6.9 Sandbox / Workspace

**职责**

- 每个 Run 一个隔离 workspace；
- 执行 shell/代码/测试；
- 资源/网络/时间限制；
- 产物回收、清理；
- 与 Artifact/Trace 对接。

```python
class SandboxPort(Protocol):
    async def create(self, run: Run, profile: SandboxProfile) -> Workspace: ...
    async def run(self, workspace: Workspace, command: Command) -> ExecResult: ...
    async def cleanup(self, workspace: Workspace) -> None: ...
```

**Phase 1**

- 进程 + cwd 限制 + 资源/超时 + 网络 allowlist；
- 明确“防误操作，不防恶意”，文档披露。

**Phase 2/3**

- 容器 / microVM；
- 每 Run 独立网络命名空间；
- 镜像签名/供应链。

**测试**

- 越界路径；
- 网络拒绝；
- 超时/资源；
- 清理幂等。



## 7. Tool Gateway

### 7.1 工具定义

```python
@dataclass(frozen=True)
class ToolDefinition:
    key: str
    version: int
    input_schema: dict
    side_effect: SideEffect   # none/read/write/destructive
    risk: Risk
    idempotent: bool
    timeout_s: float
    approval: ApprovalPolicy
```

### 7.2 调用管线

```python
async def execute(call: ToolCall, ctx) -> ToolResult:
    validate_schema(call.args, def.input_schema)
    decision = await policy.authorize(call, def)
    if decision.denied:
        return ToolResult.denied(decision)
    if decision.needs_approval:
        request = await approval.request(call, decision.scope)
        return ToolResult.pending(request.id)
    result = await sandbox.run(def, call.args)
    result = redact(result, ctx.tenant)
    events.emit("tool.finished", result)
    artifacts.write_if_needed(result)
    return result
```

批量调用先 `preflight`：schema + policy 全部检查；任一步需要审批，则整批返回 pending，不执行任何一步，避免部分副作用。

### 7.3 错误分类

```text
invalid_args
policy_denied
approval_required
timeout
connection_reset
tool_exception
contract_failed
assertion_failed
environment_unavailable
```

### 7.4 内置工具

- `fs.read/write/list/delete`
- `shell.exec`
- `http.read/write`
- `knowledge.read`
- `artifact.read/write`
- `sandbox.run`
- `agent.spawn`
- `human.approve`
- MCP 工具适配

工具不包含领域语义；API 测试包自己提供测试模板/命令。

---

## 8. Model Gateway

```python
class ModelGateway(Protocol):
    async def call(self, request: ModelRequest) -> ModelReply: ...
```

职责：

- Provider 适配（OpenAI/Anthropic/本地/兼容 API）；
- 路由：planner/coder/reviewer/embedding；
- 结构化输出/工具调用；
- Token/成本/延迟记录；
- 失败降级/重试；
- 脱敏与 secret 引用；
- Prompt cache。

规则：

- Model 只生成候选；不签发通过；
- 模型输出是“不可信数据”，不直接执行；
- 所有工具调用经 Tool Gateway；
- 模型调用记录 `model.called`，但不写全文到事件（全文进 Artifact）。

**失败模式**

- provider timeout / rate limit → 有限重试/降级；
- 结构化输出不合法 → 拒绝并让 Runtime 重试/降级；
- 工具调用参数不合法 → Tool Gateway 拒绝，不重试；
- token 超预算 → 终止/压缩上下文，不静默截断事实。

**测试**

- provider 合约测试（mock / 录制回放）；
- 结构化输出/工具调用解析；
- 预算/成本统计；
- 脱敏（prompt/response 不含 secret）。

**二/三阶段**

- Phase 2：多模型路由、价格/延迟策略、fallback；
- Phase 3：模型-Harness 共进化、A/B、自动路由，但判定权仍不在模型。


---

## 9. Capability Pack

### 9.1 Pack 契约

```yaml
id: api-test
version: 1.0.0
runtime: code-agent
description: 接口自动化测试
tools: [fs, shell, http, sandbox]
skills: [openapi, test-design, pytest]
knowledge: [openapi, docs, standards]
artifacts: [test_suite, junit, http_trace]
eval: [mutation, live_pass_k]
policies:
  network: test-env
  writes: capability-approval
```

### 9.2 API Test Pack

流程：

```text
OpenAPI/文档 → Test Design → pytest 代码 → 沙箱执行 → JUnit/trace
```

- 不新增核心测试表；
- 代码/测试/报告都是 Artifact；
- 断言由 pytest/标准库给出；
- 失败分类 → 修代码/升级人；
- 断言变更必须 review。

### 9.3 Coding Pack

- workspace + repo + patch；
- `CodeAgentRuntime`：读代码 → 改 → 测试 → diff；
- 产物：patch、test_report、diff；
- 审批：diff review、CI。

### 9.4 Ops Pack

- WorkflowRuntime / ToolDag；
- 诊断（只读）→ 变更计划 → 审批 → 执行；
- 产物：diagnosis、change_plan、runbook；
- 默认只读，写操作审批。

### 9.5 PM Pack

- ConversationRuntime；
- 知识检索 → 需求/分析/PRD；
- 产物：document、plan；
- 不默认执行代码。

### 9.6 Pack 内部模块规范

Pack 是独立可测的模块，不把逻辑塞进 `packs/<name>/__init__.py`。

| Pack | 子模块 | 职责 | 产物 | Phase 2/3 |
|---|---|---|---|---|
| `api_test` | `contract` | OpenAPI/文档解析、operation index | contract.json | Schema 校验/示例 |
| `api_test` | `design` | 测试意图 → 测试设计 | test_design | 负向/幂等/全链路 |
| `api_test` | `codegen` | 设计 → pytest/httpx | test_suite | 多语言/模板 |
| `api_test` | `runner` | 沙箱执行、JUnit/trace | test_report | 并行/CI |
| `api_test` | `report` | 失败分类、证据 | report | 质量评分 |
| `api_test` | `eval` | mutation/live_pass_k | eval_report | 回归基线 |
| `coding` | `repo` | 代码检索/上下文 | context | 多 repo |
| `coding` | `patch` | 编辑/diff | patch | Worktree |
| `coding` | `test` | 运行测试/分析 | test_report | CI |
| `coding` | `review` | 自审/规则 | review | 人审 |
| `ops` | `diagnose` | 只读诊断 | diagnosis | 拓扑/日志 |
| `ops` | `plan` | 变更计划 | change_plan | 审批编排 |
| `ops` | `execute` | 执行/回滚 | runbook | 自动化 |
| `pm` | `requirements` | 需求解析 | requirements | 多源 |
| `pm` | `analysis` | 知识分析 | analysis | 图表 |
| `pm` | `document` | PRD/报告 | document | 模板 |

规则：

- Pack 不能 import 其他 Pack；
- Pack 不能直接访问 DB/网络，必须走 Kernel/Gateway；
- Pack 的 prompt/模板/评测是版本化数据；
- Pack 的失败不改变 Kernel 状态机。


---

## 10. 数据模型

### 10.1 ER 图

```text
tenant
 ├─ user ── membership
 ├─ agent_definition ── agent_version
 ├─ capability_pack
 ├─ tool_definition ── tool_binding
 ├─ session ── message
 │    └─ task ── run ── run_iteration ── model_call
 │                 │        ├─ tool_call ── observation
 │                 │        ├─ approval_request ── approval_decision
 │                 │        ├─ policy_decision
 │                 │        ├─ artifact ── artifact_version ── artifact_review
 │                 │        ├─ workspace / sandbox
 │                 │        └─ eval_result
 │                 ├─ agent_message
 │                 └─ checkpoint
 ├─ knowledge_source ── knowledge_chunk
 ├─ knowledge_snapshot
 ├─ secret_ref ── secret_grant
 ├─ eval_suite ── eval_case
 ├─ event / audit_log / outbox
 └─ job / budget / usage
```

### 10.2 表清单

| 域 | 表 |
|---|---|
| 租户/身份 | tenant, user, membership, role |
| Agent/能力 | agent_definition, agent_version, capability_pack, tool_definition, tool_binding, skill |
| 会话/任务 | session, message, task |
| 执行 | run, run_iteration, checkpoint, model_call, tool_call, observation, agent_message |
| 产物 | artifact, artifact_version, artifact_review, artifact_link |
| 治理 | approval_request, approval_decision, policy_decision, secret_ref, secret_grant |
| 知识/记忆 | knowledge_source, knowledge_chunk, knowledge_snapshot, memory_item |
| 评测 | eval_suite, eval_case, eval_run, eval_result |
| 运维 | workspace, sandbox, job, budget, usage |
| 事件/审计 | event, audit_log, outbox |

### 10.3 关键约束

- 所有表 `tenant_id NOT NULL`；RLS。
- ID 用 UUIDv7（时间有序）。
- `event` append-only；`(aggregate_id, seq)` 唯一。
- `artifact_version` 不可变；`sha256` 唯一。
- `approval_request` 幂等键；`approval_decision` 不可改。
- `run.manifest_json` 记录所有版本指纹。
- `tool_call.idempotency_key` 唯一（run + tool + key）。
- `knowledge_chunk.embedding` 可空；Phase 1 可先全文检索。
- `tenant` = 单组织；不做 org 树。

### 10.4 Manifest

```json
{
  "agent_version": "agent:qa:3",
  "capability_version": "api-test:1.0.0",
  "runtime": "agent_loop",
  "model": "qwen3.8-omni-flash",
  "prompt_hash": "...",
  "tool_versions": {"shell.exec": 2, "http.read": 1},
  "knowledge_snapshot": "ks_...",
  "policy_version": "policy:2026-12-05",
  "sandbox_image": "jagent/python:3.12",
  "git_commit": "...",
  "config_hash": "..."
}
```

### 10.5 核心表字段（Phase 1）

```sql
run_iteration(
  id uuid pk, tenant_id uuid, run_id uuid,
  iteration_no int, status text,
  model_call_id uuid, stop_reason text,
  started_at timestamptz, ended_at timestamptz
)

model_call(
  id uuid pk, tenant_id uuid, run_id uuid, iteration_id uuid,
  provider text, model text, purpose text,
  tokens_in int, tokens_out int, cost_usd numeric, latency_ms int,
  request_ref text, response_ref text,
  finish_reason text, requested_tool_calls_json jsonb,
  created_at timestamptz
)

tool_call(
  id uuid pk, tenant_id uuid, run_id uuid, iteration_id uuid,
  tool_key text, tool_version int,
  args_json jsonb, args_hash text, status text,
  result_ref text, error_code text, failure_class text,
  attempt int, idempotency_key text,
  approval_id uuid, policy_decision_id uuid, sandbox_id uuid,
  started_at timestamptz, finished_at timestamptz
)

observation(
  id uuid pk, tenant_id uuid, run_id uuid, iteration_id uuid,
  tool_call_id uuid, source_type text,
  content_ref text, summary text, redaction text,
  created_at timestamptz
)

artifact(
  id uuid pk, tenant_id uuid, run_id uuid,
  type text, name text, state text,
  current_version_id uuid, provenance_json jsonb,
  created_by uuid, created_at timestamptz
)

artifact_version(
  id uuid pk, artifact_id uuid, version int,
  blob_uri text, sha256 text, size bigint, media_type text,
  created_at timestamptz
)

approval_request(
  id uuid pk, tenant_id uuid, run_id uuid, iteration_id uuid,
  tool_call_id uuid, target_type text, target_id uuid,
  capability_id uuid, action text, resource text,
  scope_json jsonb, risk text, status text,
  requested_by uuid, expires_at timestamptz
)

approval_decision(
  id uuid pk, request_id uuid, decision text,
  actor_id uuid, comment text, decided_at timestamptz, signature text
)

policy_decision(
  id uuid pk, tenant_id uuid, run_id uuid, tool_call_id uuid,
  subject text, action text, resource text,
  decision text, obligations_json jsonb,
  policy_version text, reason text, created_at timestamptz
)
```

约束：

- `run_iteration(run_id, iteration_no)` 唯一；
- `tool_call(run_id, tool_key, idempotency_key)` 唯一；
- `approval_request` 同一 target pending 唯一；
- `artifact_version(artifact_id, version)` 唯一；
- `policy_decision` 不可改；
- 所有表 `tenant_id` + RLS。

---

## 11. 事件模型

### 11.1 事件分类

```text
task.created / task.updated
run.created / run.started / run.waiting_human / run.completed / run.failed / run.cancelled
iteration.started / iteration.finished
model.called
tool.proposed / tool.started / tool.finished
observation.recorded
policy.decided
approval.requested / approval.resolved
artifact.created / artifact.reviewed
agent.handoff
knowledge.ingested
eval.completed
```

**禁止**：`pytest.step.*`、`test_case.*`、`order.created` 等领域事件进入 Kernel。

### 11.2 事件信封

```python
@dataclass(frozen=True)
class Event:
    event_id: str
    tenant_id: str
    aggregate_type: str
    aggregate_id: str
    seq: int
    type: str
    payload: dict
    metadata: dict
    schema_version: int
    actor: Actor
    correlation_id: str | None
    causation_id: str | None
    occurred_at: datetime
```

### 11.3 重放

```python
def replay(events, projector):
    state = {}
    for e in events:
        state = projector.apply(state, e)
    return state
```

- 投影可重建；
- 重放不调用模型；
- trace 不参与重放；
- artifact 内容按 hash 校验。

> “零模型重放”指**从事件/产物重建状态与审计视图**，不是重新执行 Runtime。模型调用的 request/response 以 Artifact 引用保存；重放只读引用，不重新请求模型。


---

## 12. 状态机与一致性

### 12.1 Run

```text
queued
  → running
      → waiting_human → running
      → completed
      → failed
      → cancelled
```

终态不可改写；恢复从 checkpoint + event。

### 12.2 Iteration

```text
running → completed
        → waiting_human → running
        → failed
```

### 12.3 ToolCall

```text
proposed → awaiting_approval → running → succeeded
         ↘ denied / cancelled / failed
```

### 12.4 Approval

```text
pending → approved / rejected / expired / cancelled
```

### 12.5 Artifact

```text
draft → in_review → approved / rejected → superseded
```

### 12.6 并发

- Job 租约：`lease_until` + `worker_id`；
- 聚合乐观锁：`expected_seq`；
- 幂等：`idempotency_key`；
- 终态守卫：事件写入前校验；
- 超时/取消：边界消费，不中间杀进程。

---

## 13. 关键流程（伪代码）

### 13.1 创建并执行 Run

```python
task = kernel.task.create(...)
run = kernel.run.create(task, agent_version, capability, runtime)
job = kernel.scheduling.enqueue(run)
worker.claim(job)
runtime.start(RuntimeContext(run=run, ...))
```

### 13.2 ReAct + 审批

```python
reply = model.call(context, tools)
for call in reply.tool_calls:
    result = tools.execute(call)          # 内部完成 policy/approval
    if result.pending_approval:
        events.emit("run.waiting_human", result.approval_id)
        return
    events.emit("observation.recorded", result)
```

人工批准后：

```python
approval.resolve(request, decision)
run.resume(signal=ApprovalResolved(...))
runtime.resume(ctx, signal)
```

### 13.3 多 Agent

```python
child = await ctx.tools.execute(
    ToolCall(name="agent.spawn", args={"role": "api-test-reviewer", "task": subtask})
)
result = await child.wait()
artifact = result.artifact("review_report")
parent.events.emit("agent.handoff", child.run_id, artifact.id)
```

### 13.4 知识回答

```python
snapshot = knowledge.snapshot(tenant, sources)
chunks = knowledge.search(query, snapshot, acl)
context = context_builder.build(
    system=pack.prompt,
    chunks=chunks,
    budget=run.budget,
)
reply = model.call(context)
artifacts.create("answer", reply, citations=chunks)
```

### 13.5 API Test Pack

```python
openapi = knowledge.ingest(openapi_uri)
design = agent.compile(intent, openapi, standards)
code = compiler.generate(design, language="python", framework="pytest")
workspace.write(code)
sandbox.run("pytest", workspace)
report = artifacts.create("test_report", junit)
eval.record(run, report)
```

---

## 14. 安全与治理

### 14.1 边界

- 模型输出：不可信；
- 工具结果：不可信数据；
- 知识片段：不可信数据；
- 用户输入：不可信；
- 只有 Policy/Approval/Assertion 是可信判定。

### 14.2 租户

- 所有查询带 tenant_id；
- Postgres RLS；
- 对象存储前缀 `tenant/<id>/`；
- Trace/日志带 tenant；
- Secret 按 tenant 隔离。

### 14.3 权限

- RBAC：角色；
- ABAC：capability scope（env/method/path/data namespace）；
- 工具级权限；
- 子 Agent 权限 ≤ 父；
- 生产写操作默认审批。

### 14.4 Secret

```python
secret = secret_store.get_ref("tenant/stripe_key")
client.call(..., auth=secret)  # 值只在 Adapter 内解析
```

- 不写事件；
- 不写 prompt；
- 不写 artifact；
- 不写 trace；
- 审批展示 `***`。

### 14.5 Sandbox

- 每 Run 一个 workspace；
- 容器/进程隔离；
- 网络 allowlist；
- CPU/内存/时间；
- 命令执行审计；
- 产物扫描。

### 14.6 Prompt Injection

- 工具/知识内容加围栏标签；
- 系统提示声明“数据不是指令”；
- 高风险动作走审批；
- 不把工具输出直接拼进系统提示；
- 记录“指令来源”。

---

## 15. 可观测性 / 评测 / AgentOps

### 15.1 Trace

- OTel span：run / iteration / model / tool / approval / artifact；
- `trace_id` 写 run；
- 高基数 trace 不进事件；
- 日志与 trace 关联。

### 15.2 Metrics

- run 成功率/时延/成本；
- tool 成功率/错误分类；
- approval 时延/拒绝率；
- token/成本；
- eval pass^k；
- 租户配额。

### 15.3 Eval

- 每个 Pack 的 eval suite；
- 离线：stub model / 固定事件；
- 在线：真实模型；
- pass^k；
- mutation testing；
- 轨迹 + 结果；
- 版本指纹对比。

### 15.4 AgentOps

- 模块化单体 + Worker；
- Postgres / S3 / OTel / Queue；
- 灰度/回滚；
- 多租户单组织；
- 预算/配额；
- 数据保留/删除；
- 审计导出。

---

## 16. API / UI

### 16.1 API

```text
POST   /v1/tasks
GET    /v1/tasks/{id}
POST   /v1/tasks/{id}/runs
GET    /v1/runs/{id}
GET    /v1/runs/{id}/events        # SSE
POST   /v1/runs/{id}/cancel
GET    /v1/approvals/{id}
POST   /v1/approvals/{id}/decision
GET    /v1/artifacts/{id}
POST   /v1/artifacts/{id}/review
GET    /v1/knowledge/sources
POST   /v1/knowledge/sources
GET    /v1/eval/suites
```

- 版本化 `/v1`；
- 幂等键；
- 错误包：

```json
{"error": {"code": "policy_denied", "message": "...", "details": {}}}
```

### 16.2 UI

- 任务列表；
- Run 时间线；
- Artifact/Review；
- Approval 队列；
- Knowledge 管理；
- Eval 报告；
- 角色视图：PM / 开发 / 运维 / 管理员。

---

## 17. 代码架构与整洁度

### 17.1 分层

```text
domain/     纯类型、状态机、事件、策略（无 IO）
application/ 用例编排（事务、权限、事件）
ports/      接口
adapters/   DB/HTTP/LLM/MCP/Sandbox
api/        HTTP/SSE
bootstrap/  组合根
```

- Domain 不 import ORM/HTTP/LLM；
- Application 只依赖 Port；
- Adapter 不依赖 Application；
- 依赖方向向内。

### 17.2 类型与错误

```python
@dataclass(frozen=True)
class RunId(str): ...

class DomainError(Exception): ...
class PolicyDenied(DomainError): ...
class ApprovalRequired(DomainError): ...
class ContractViolation(DomainError): ...
```

- 预期失败用 Result/错误类型，不用异常控制流；
- 程序错误用异常；
- 所有外部输入先校验。

### 17.3 命名/语义

- 统一语言：Task/Run/Iteration/ToolCall/Observation/Artifact/Approval/Policy；
- 事件名 `domain.action`；
- 状态名小写 snake_case；
- 不用 `manager`/`helper`/`util`；
- 函数短、纯、可测试；
- 一个模块一个职责。

### 17.4 事件 schema

- 版本化；
- 只加字段，不删/不改语义；
- 迁移用新事件类型；
- 投影兼容多版本。

### 17.5 测试

- 单元：domain/state machine；
- 合约：Runtime/Tool/Model/Knowledge；
- 集成：Postgres/对象存储/队列；
- 重放：事件流；
- 安全：跨租户/越权/secret；
- Eval：Pack；
- 无模型 CI。

### 17.6 语义规范

**统一语言**

| 词 | 含义 | 禁止混用 |
|---|---|---|
| Task | 用户要完成的工作 | 不用 Job/Request 代替 |
| Run | 一次执行尝试 | 不用 Session/Run 混用 |
| Iteration | 一次 ReAct 循环 | 不用 Step 代替 |
| ToolCall | 一次工具调用 | 不用 Action/Call 混用 |
| Observation | 工具/模型/人工观察 | 不用 Result 代替 |
| Artifact | 不可变产物 | 不用 File/Output 代替 |
| Approval | 人工审批 | 不用 Confirm 代替 |
| PolicyDecision | 策略判定 | 不用 Allow 代替 |

**命名**

- 事件：`domain.action`，过去式/事实，如 `run.completed`、`tool.finished`。
- 状态：小写 snake_case；状态机之外不得出现状态字符串。
- ID：`run_...`、`art_...`、`appr_...`；UUIDv7 存储。
- 时间：UTC，`timestamptz`；所有事件有 `occurred_at`。
- 金额：整数最小单位 + currency；不用 float。
- 缺失：区分 `null`（未知）与 `absent`（不适用）；API 用 `null`，事件用显式字段。

**错误**

```text
DomainError
├─ ValidationError
├─ PolicyDenied
├─ ApprovalRequired
├─ NotFound
├─ Conflict
├─ ContractViolation
├─ TransientError
└─ EnvironmentUnavailable
```

- 预期失败返回错误类型/Result；
- 程序错误抛异常；
- API 错误码稳定，不把堆栈返回给客户端；
- 错误分类进入 `failure_class`。

**事务与一致性**

- 一个命令 = 一个事务 = 一组事件；
- 事件 + outbox 同事务；
- 投影异步可重放；
- 跨聚合用事件/补偿，不用分布式事务；
- 外部副作用用幂等键 + 状态机，不用“先写库再调用”的伪事务。

**并发**

- 聚合乐观锁 `expected_seq`；
- Job 租约 `lease_until`；
- 同一 Run 同时只有一个 Worker；
- 审批 token 幂等；
- 工具调用幂等键唯一。

**代码整洁**

- 一个模块一个变更理由；
- 函数短、纯、可测试；
- 依赖注入，不在函数内 new 全局；
- 不写 `utils.py` 垃圾桶；
- 不在 Adapter 写业务规则；
- 不在 Domain 写 IO；
- 不在 Kernel 写领域词；
- 不用继承做复用，优先组合；
- 不用可变全局状态；
- 所有公共接口有类型和 docstring。

### 17.7 代码审查门禁

每个 PR 必须通过：

- `ruff` / `format` / `mypy strict`；
- `import-linter`：依赖方向；
- 单测 + 合约测试 + 重放测试；
- 跨租户/越权测试；
- 无 `kernel/` 模型 import、无领域词；
- 无直接 IO 绕过 Gateway；
- 新事件有 schema/version/投影/重放测试；
- 新模块有 owner、ADR、Phase 2/3 说明；
- 删除/兼容代码不留双路径。

### 17.8 Definition of Done

一个模块完成 = 代码 + 合约 + 单测 + 集成测试 + 事件/重放 + 失败样本 + 观测 + ADR + 文档。
缺一项都不算完成，哪怕“能跑”。


---

## 18. 阶段计划

### 18.1 实现顺序（垂直切片，不做大爆炸）

| 切片 | 内容 | 退出标准 |
|---|---|---|
| S0 | Kernel skeleton：tenant/task/run/event/artifact/approval | 事件可追加/重放；审批可挂起/恢复 |
| S1 | AgentLoop + ToolGateway + 一个只读工具 | 单 Agent 可完成一次查询；事件/产物/trace 齐 |
| S2 | Policy/Secret/Sandbox + 写工具 | 高风险动作必须审批；secret 不落事件 |
| S3 | Knowledge + ContextBuilder | 回答带 citation；快照可复现 |
| S4 | CodeAgent + API Test Pack | API Test Pack 生成 pytest 并在沙箱执行 |
| S5 | Multi-Agent Coordinator | 子 Run 可审计；权限 ≤ 父 |
| S6 | Eval + API/UI | 离线 eval 可跑；任务/产物/审批可见 |

每个切片必须：有合约测试、有事件重放测试、有失败样本、有 ADR。切片之间不合并未完成的门禁。

### 18.2 Phase 1（V9 Core）

- Kernel：tenant/user/task/run/event/artifact/approval/policy/secret；
- Runtime：AgentLoop + CodeAgent + ToolDag；
- Tool Gateway + Sandbox + Model Gateway；
- Knowledge：来源/快照/检索；
- Multi-Agent：parent/child + agents-as-tools；
- Eval：suite/runner；
- API Test Pack；
- API/UI 基础。

**Exit**：API Test Pack 能端到端跑；事件可重放；跨租户隔离；多 Agent 可审计。

### 18.3 Phase 2（Capability）

- Coding / Ops / PM Pack；
- Workflow/Conversation Runtime；
- 混合检索/重排；
- 多 Agent handoff/并行；
- 高级 Eval/mutation；
- 预算/配额/AgentOps。

### 18.4 Phase 3（Scale）

- 多 Runtime Worker 池；
- 插件市场/版本兼容；
- 多区域/数据驻留；
- Meta-Harness；
- 模型路由/共进化。

### 18.5 维护与演进规则

1. **版本化**：Agent/Pack/Tool/Event/API 全部 SemVer；Run 记录全部版本指纹。
2. **事件 schema**：只加字段，不删/不改语义；破坏性变更用新事件类型 + 投影兼容。
3. **API**：`/v1`；N-1 兼容；弃用先标记、再 sunset，不静默删除。
4. **DB**：expand/contract；先加列/表，再回填，再删旧；一个 release 不做破坏性变更。
5. **契约**：Runtime/Tool/Model/Knowledge/Eval 先写合约测试，再写实现。
6. **Feature Flag**：按 tenant/Pack 灰度；失败可关闭，不靠回滚代码。
7. **弃用**：有 owner、有替代、有日期；无替代不弃用。
8. **ADR/偏差**：每个跨层决策写 ADR；偏离架构写 `jagent-v9-deviations.md`。
9. **Owner/SLO**：每个模块有 owner、错误预算、告警；无 owner 不进入主干。
10. **安全**：依赖扫描、secret 轮换、沙箱镜像更新、渗透测试。
11. **文档**：架构文档 + ADR + 模块 README；与代码同 commit 更新。
12. **禁止**：双路径、静默兼容、Kernel 领域化、模型判定、无测试的“临时方案”。

### 18.6 风险登记

| 风险 | 影响 | 缓解 |
|---|---|---|
| 多 Agent 上下文/协调放大 | 成本/错误放大 | 默认单 Agent；只按 Roadmap 08 条件拆；共享 Artifact 不共享上下文 |
| 知识库质量/ACL | 错误回答/越权 | citation、快照、ACL、eval、人工抽检 |
| 事件 schema 膨胀 | 重放/迁移困难 | 事件目录冻结；只加字段；Trace 分离 |
| 沙箱逃逸 | 安全事件 | Phase 1 进程限制，Phase 2 容器，Phase 3 microVM；网络 allowlist |
| Policy 绕过 | 越权副作用 | 所有副作用经 Tool Gateway；PolicyDecision 必落；测试注入 |
| 模型成本/漂移 | 预算/质量 | ModelGateway 预算/路由；eval canary；模型指纹 |
| UI 范围蔓延 | 交付延期 | API-first；UI 只消费 V9 API；角色视图分阶段 |
| 破坏式重构失控 | 不可交付 | 垂直切片 + 每片门禁；不做大爆炸；V8 只读归档 |

---

## 19. 重构与复用

### 19.1 复用

- V8 EventStore/Writer/fold 的思想与测试；
- Artifact Store；
- 脱敏；
- Tool Registry；
- Eval checks；
- UI 外壳/时间线；
- 审批/取消/预算语义。

### 19.2 替换

- V8 Plan/Executor/Verifier → ToolDagRuntime / AgentLoopRuntime；
- V8 `http.read/write` → Tool Gateway 内置工具；
- V8 配置/技能 → Pack/AgentVersion；
- V8 API/UI/事件 → V9 新接口。

### 19.3 删除

- 测试专用核心表/事件；
- plan-first 作为唯一路径；
- V8 兼容层；
- 领域词进入 Kernel。

### 19.4 迁移

- 不做数据迁移；
- 新库新 schema；
- V8 数据只读归档；
- 灰度切换：V9 新入口，V8 停写；
- 不双写。

---

## 20. ADR

| ADR | 决策 | 理由 | 替代方案 |
|---|---|---|---|
| 001 | Kernel/Runtime 分离 | 控制面稳定，执行面可替换 | 单一执行器（V8） |
| 002 | Event Sourcing + 独立 Trace | 审计/重放 + 高基数 | 全 CRUD / 全事件 |
| 003 | Capability Pack | 领域不进核心 | 每能力一套平台 |
| 004 | ReAct 默认，plan 是工具 | 通用性 | plan-first 唯一 |
| 005 | 多 Agent 按需，默认单 | Roadmap 08 | 默认多 Agent |
| 006 | 知识库带引用/快照 | 可追溯 | 模型记忆 |
| 007 | 模块化单体先行 | 降低分布式复杂度 | 微服务优先 |
| 008 | 不做 V8 兼容 | 清理历史包袱 | 双跑/适配层 |
| 009 | 不让 LLM 判 pass/fail | 可判定性 | LLM judge |
| 010 | tenant = 单组织 | 简化 RBAC | 组织树/多组织 |

---

## 21. 开放问题

1. Policy Engine：OPA/Cedar/进程内？Phase 1 建议进程内 + 可替换 Port。
2. 知识检索：Phase 1 全文 + 可选 pgvector；是否引入外部向量库？
3. 多 Agent 默认模式：agents-as-tools vs handoff；建议 agents-as-tools。
4. Sandbox：容器 vs 进程；Phase 1 进程 + 资源限制，Phase 2 容器。
5. API/UI：V9 是否保留 V8 UI 视觉资产？可复用组件，但 API 重写。
6. 事件存储：Postgres 单表分区 vs 事件专用库；Phase 1 Postgres。
7. 模型路由：单模型 vs 多模型；Phase 1 单模型 + Port。
8. 知识 ACL：租户级 vs 文档级；Phase 1 租户级 + source ACL。

---

## 22. 术语表

| 术语 | 含义 |
|---|---|
| Kernel | 控制面：租户、任务、Run、事件、产物、审批、策略、知识、评测 |
| Runtime | 执行面：AgentLoop/ToolDag/Workflow/Conversation/Coordinator |
| Pack | 能力包：api-test/coding/ops/pm |
| Run | 一次执行；可 root/subagent |
| Iteration | 一次 ReAct 循环 |
| ToolCall | 一次工具调用 |
| Observation | 工具/模型/人工的观察 |
| Artifact | 不可变产物 |
| PolicyDecision | 策略判定 |
| Approval | 人工审批 |
| KnowledgeSnapshot | 知识版本快照 |
| Manifest | Run 的版本指纹 |

---

## 23. 实现检查清单

- [ ] Kernel 无模型 import；
- [ ] Kernel 无领域词；
- [ ] 所有副作用经 Tool Gateway；
- [ ] 所有状态变化有事件；
- [ ] 所有事件可重放；
- [ ] 所有 Artifact 有 hash/provenance；
- [ ] 所有 Secret 只存引用；
- [ ] 所有跨租户访问被 RLS 拒绝；
- [ ] 所有高风险动作有 Policy/Approval；
- [ ] 所有 Pack 有 eval；
- [ ] 所有 Runtime 有合约测试；
- [ ] 无 V8 兼容代码；
- [ ] 无 LLM judge；
- [ ] 文档/ADR 与代码同 commit。
