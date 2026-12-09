# V9 决策台账（D-V9-xxx）

> **Status: 权威。** 与 `s1.md`/`lite.md`/`target-state.md` 冲突时，以本文件为准。
> 规则：决策只追加，不删除；被取代写 `superseded by D-V9-xxx`。
> 每个决策必须有：结论、理由、阶段、触发/退出条件。
> 新决策必须同步更新：`README.md` 阅读顺序（如影响）、`s1.md`（如影响范围）、`lite.md`（如影响接口）。

---

## 1. 已锁定决策

| ID | 决策 | 理由 | 阶段 | 状态 |
|---|---|---|---|---|
| **D-V9-001** | **采用 V9-Lite，不直接实施 target-state 平台** | 先验证 Harness + 一个 wedge；避免平台税和 12 个月不可交付 | S1 | locked |
| **D-V9-002** | ~~同仓破坏式重构；不做 V8 兼容层、不做数据迁移~~ | 历史条目：直接替换 V8 的假设已修正 | S1 | superseded by D-V9-016 |
| **D-V9-003** | **S1 单租户部署，所有表预留 `tenant_id`；目标态多租户单组织** | 没有多客户前不做 RBAC/RLS/计费；保留隔离 seam | S1/Phase 3 | locked |
| **D-V9-004** | ~~S1 只做 Harness Core + API Test App~~ | 旧产品目标（测试平台）的产物；方向已改为通用 Agent | S1 | superseded by D-V9-019 |
| **D-V9-005** | **默认单 Agent；`agent.spawn` 只留接口，不实现 Coordinator** | Roadmap 08：70% 多 Agent 可简化为单 Agent + 工具 | S1/Phase 2 | locked |
| **D-V9-006** | **知识库先做 Adapter（OpenAPI/docs/外部检索），不做 Kernel 知识库** | RAG 商品化；先验证单 Agent 是否需要自建 | S1/Phase 2 | locked |
| **D-V9-007** | **S1 用 append-only audit + Artifact + 事件折叠；不做全事件溯源平台** | 审批/审计需要事件；全量事件溯源成本和收益不匹配 | S1 | amended by D-V9-020 |
| **D-V9-008** | **模型不签发 pass/fail；`run.completed` 只表示循环结束，不等于成功；判定走断言/评测/策略** | 可判定性；防止 LLM judge 偏差与"完成即通过"的误导 | 永久 | locked |
| **D-V9-009** | **薄 Harness：核心只保留 Loop/Tool/Context/Sandbox/Artifact/Approval/Trace** | 符合 Roadmap 03/18；模型升级时好替换 | 永久 | locked |
| **D-V9-010** | ~~API Test 用 codegen + pytest + sandbox~~ | 旧产品目标；通用 ReAct 不再内置测试 App | S1 | superseded by D-V9-019 |
| **D-V9-011** | ~~V8 只复用 event/approval/artifact/redaction 的思想与测试；Plan/Executor 降为 ToolDagRuntime~~ | 只复用"思想"会丢掉 V8 已硬化的工程资产 | S1 | superseded by D-V9-018 |
| **D-V9-012** | **S1 6 周 timebox；不达标停止加平台能力，先修 wedge** | 防止平台化失控；用退出标准约束范围 | S1 | locked |
| **D-V9-013** | **文档权威顺序：decisions > s1 > lite > target-state > Roadmap** | AI 上下文会漂移；必须有单一权威入口 | 永久 | locked |
| **D-V9-014** | **V8 宪法不适用于 V9；V9 新宪法在 Phase 0 写** | V8 §0/§3 与 V9 ReAct/多 Agent 冲突；不能静默漂移 | Phase 0 | locked |
| **D-V9-015** | ~~V8 与 V9 并行演进：V8 稳定维护，V9 独立架构/包~~ | 用户裁决：V8 不再运行，不并行；单轨替换 | S1 | superseded by D-V9-016 |
| **D-V9-016** | **V8 停止作为并行运行时；V9 单轨替换。V8 代码只作为复用素材与行为参考，不再维护产品面** | 双轨会带来双语义、双测试、双入口；用户已决定停止 V8 | S1 | locked |
| **D-V9-017** | **ReAct 是唯一执行模型。删除 plan-first：`plan.frozen`/`executor`/`plancheck`/`session.turn` 等词汇与模块不得进入 V9** | 用户裁决：不再做 plan-first | S1 | locked |
| **D-V9-018** | **V8 复用分三档：原样搬 / 改接口搬 / 不能搬。禁止把 plan-first 词汇一起搬进新 loop** | 完全重写浪费已硬化的沙箱/工具/评测；无差别复用会把旧架构带回来 | S1 | locked |
| **D-V9-019** | **S1 = 通用 ReAct Harness + `generic` profile；不做 API Test App；App 降级为可选 Profile（Phase 2 再引入）** | 用户目标改为通用 Agent；没有第二个场景前不做 App 抽象 | S1 | locked |
| **D-V9-020** | **保留 V8 事件库（SQLite append-only + fold）作为审计、轨迹与状态来源；不做全事件溯源平台** | 事件库已写好且被测试覆盖；回放/审计/评测都用得上；比"只做 audit 表"更省 | S1 | locked |
| **D-V9-021** | **不做 V8 数据迁移。V8 数据归档只读；V9 使用新数据根（`data/v9`）** | 事件 schema 不同，迁移只会制造双语义；本地数据无合规迁移需求 | S1 | locked |
| **D-V9-022** | **Harness 厚度原则：够用即薄；为移除而构建；每个组件必须写明"何时可以删"（Roadmap 03/18）** | 防止脚手架债务变成承重墙；模型升级后能减薄 | 永久 | locked |
| **D-V9-023** | **S1 默认边界：OTel 只留 span 结构不接后端；不做 token 流式（一次性返回 + 日志 SSE）；会话串行，不做并发隔离** | 先把单循环跑通；这三项是体验/运维增强，不是 S1 核心 | S1 | locked |

---

## 2. 后置能力与触发条件

> 未满足触发条件，不得实现；只能留 Port/接口。

| 能力 | 触发条件 | 当前处理 | 目标阶段 |
|---|---|---|---|
| 多租户 RBAC/RLS | 有第二个组织/客户，或审计要求强制隔离 | 单租户；表留 `tenant_id` | Phase 3 |
| 知识库 Kernel | 单靠文档 Adapter 不够；跨文档检索/引用成为瓶颈 | Knowledge Adapter（文件/外部） | Phase 2 |
| 多 Agent Coordinator | Roadmap 08 四条件之一成立，且单 Agent + 工具实测不足 | `agent.spawn` 接口占位，不实现 | Phase 2 |
| 全事件溯源平台 | 审计/恢复要求超过 append-only + fold，且事件量可控 | 事件库 + fold；不做 projection/outbox | Phase 3 |
| 自建 Eval 平台 | 两个以上场景需要统一评测，手工 eval 成为瓶颈 | 复用 V8 evaluation 投影 + 任务集 | Phase 2 |
| Policy Engine（OPA/Cedar） | 进程内规则难以维护/审计，或跨团队策略 | 进程内 Policy | Phase 3 |
| Artifact Review 工作流 | 多 reviewer/合规要求，Git/PR 不够 | Git/PR + 人工 review | Phase 3 |
| 市场/插件 | 第二个场景复用 Harness 成功，且有外部开发者 | 不做 | Phase 3 |
| 多 App/Profile | 出现第二个真实场景，且 prompt/工具子集确实不同 | S1 只有 `generic` | Phase 2 |

**规则：** 触发条件不是“想做”，是“有数据/事故/用户需求证明”。

---

## 3. ADR 索引

| ADR | 决策 | 对应 D | 状态 |
|---|---|---|---|
| ADR-001 | Harness / Profile / Adapter 分层，而非 Kernel/Runtime 平台 | D-V9-001/009/019 | accepted |
| ADR-002 | ~~API Test 用 codegen + pytest + sandbox~~ | D-V9-010 | superseded |
| ADR-003 | S1 不做知识库/多 Agent/多租户 | D-V9-003/005/006 | accepted |
| ADR-004 | 审计模型：事件库 + artifact + 可选 trace | D-V9-007/020 | accepted |
| ADR-005 | V8 停止；V9 单轨；V8 代码分档复用 | D-V9-016/018 | accepted |
| ADR-006 | 模型不判定；断言/评测/策略判定 | D-V9-008 | accepted |
| ADR-007 | 默认单 Agent，`agent.spawn` 后置 | D-V9-005 | accepted |
| ADR-008 | 文档权威顺序与 AI 阅读协议 | D-V9-013 | accepted |
| ADR-009 | ReAct 单循环；删除 plan-first 词汇 | D-V9-017 | accepted |
| ADR-010 | S1 只有 generic profile；App 后置 | D-V9-019 | accepted |

> ADR 正文暂以本表 + 相关文档章节为准；Phase 0 补 `adr/ADR-xxx.md`。

---

## 4. 变更记录

| 日期 | 变更 | 影响 |
|---|---|---|
| 2026-12-05 | 建立 V9-Lite 决策台账；从 target-state 收敛到 S1 | 旧 target-state “Phase 1” 不再作为实施范围 |
| 2026-12-05 | D-V9-002 被 D-V9-015 取代：V8/V9 并行 | 当时假设 V8 继续作为产品 |
| 2026-12-06 | D-V9-015/004/010/011 被取代：V8 停止、单轨替换、ReAct、通用 harness、V8 分档复用 | S1 从 API Test App 改为通用 ReAct Harness |
| 2026-12-06 | 新增 D-V9-016…022 | 方向锁定；S1 范围重写；复用边界明确 |
| 2026-12-06 | 新增 D-V9-023 | 记录 S1 默认边界：OTel 结构、无 token 流、会话串行 |

---

## 5. 冲突处理

1. 文档冲突：以本表为准；仍不明确 → 记 `D-V9-xxx` 待裁决，不写代码。
2. 代码冲突：以 `s1.md`/`lite.md` 为准；代码偏离 → 修代码或记偏差，不静默。
3. 需求冲突：先问；不把“可能”写成“必须”。
4. 阶段冲突：S1 只做 S1；Phase 2/3 只留接口。
