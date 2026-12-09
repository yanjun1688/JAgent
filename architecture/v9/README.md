# JAgent V9 · 入口（AI First）

> **Status: V9-Lite 实施设计。** 代码从 V8 分档复用；**V8 已停止作为并行运行时**。
> 当前仓库的运行实现仍是 V8 代码，但方向已锁定为 V9：**ReAct 单循环 + 通用 profile + 薄 Harness**。
> 任何 AI/工程师进入 V9 工作前，先读本页。

---

## 0. 一句话方向

> **V9 = 薄 Harness Core（ReAct）+ 可选 Profile + Adapters。**
> 没有 plan-first，没有 API Test App，没有并行 V8。
> S1 只做**通用 ReAct Agent**：一套循环、一组通用工具、一个 `generic` profile。

```text
Profile（可选）：generic（S1） / coding / ops（Phase 2）
        │  prompt + 工具子集 + 策略默认值
Harness Core：ReAct Loop / Tool Gateway / Context / Sandbox / Artifact / Approval / Audit
        │
Adapters：Model / Sandbox / Storage / Knowledge / Telemetry
```

**Profile 不是 UI、不是服务、不是产品页**；它只是"给模型看的 prompt + 允许用的工具子集"。
S1 只有 `generic`；第二个真实场景出现前，不抽 App。

---

## 1. AI 阅读顺序（必须按序）

| 顺序 | 文档 | 状态 | 读它来回答 |
|---|---|---|---|
| 1 | [`README.md`](README.md) | 入口 | 我们现在的方向是什么？ |
| 2 | [`decisions.md`](decisions.md) | **权威** | 哪些决策已锁定？哪些是后置？ |
| 3 | [`s1.md`](s1.md) | **当前实施规格** | S1 做什么、不做什么、验收是什么？ |
| 4 | [`lite.md`](lite.md) | **当前实现架构** | Harness/Profile/Adapter 怎么分层、复用边界在哪？ |
| 5 | [`ai-playbook.md`](ai-playbook.md) | **AI 行为约束** | AI 怎么读文档、怎么写代码、怎么避免幻觉？ |
| 6 | [`glossary.md`](glossary.md) | 术语 | 统一语言，避免同名异义 |
| 7 | [`target-state.md`](target-state.md) | **参考，不是 S1** | 1–3 年目标态；不要按它的 “Phase 1” 开工 |

**权威优先级（冲突时）：**

```text
decisions.md
  > s1.md
    > lite.md
      > target-state.md
        > docs/Agent Roadmap（哲学参考，不是规格）
```

如果代码与文档冲突：**停，先改文档或记偏差，不要“以代码为准”静默漂移。**

---

## 2. 当前阶段（S1）边界

### 做

- **Harness Core**：ReAct Loop、Tool Gateway、Context、Sandbox、Artifact、Approval、Audit；
- **通用工具**：fs / shell / http / MCP / knowledge（复用 V8）；
- **`generic` profile**：一段通用 system prompt + 全量工具；
- **单用户本地**：SQLite 事件库 + 文件产物，不引 Postgres；
- **最小 eval**：5 个通用任务 + 指标 + 可复现；
- **V8 分档复用**：原样搬 / 改接口搬 / 不搬（见 `lite.md` §9）。

### 不做（S1 明确禁止）

- plan-first：`plan.frozen` / `executor` / `plancheck` / `session.turn` 等词汇与模块；
- API Test App、测试平台、pytest/OpenAPI 领域逻辑；
- 多租户 RBAC/RLS/计费；
- 知识库 Kernel（来源/分块/embedding/ACL）；
- 多 Agent Coordinator（只保留 `agent.spawn` 接口）；
- 全事件溯源平台（保留事件库 + fold，不做 projection/outbox 平台）；
- 自建 Eval 平台（复用 `evaluation` 投影）；
- V8 API/UI/事件兼容层、双写、双路径；
- App/Profile 平台（S1 只有 `generic` 一个 profile，不做多 Profile 抽象）。

---

## 3. 与 V8 的关系

**V8 已停止**（`D-V9-016`）：

- 不再并行维护、不再作为产品运行；
- V8 代码是**复用素材**，不是兼容目标；
- 复用分三档（`D-V9-018`）：
  1. **原样搬**：sandbox / registry / verify / artifacts / store / writer / http / mcp / knowledge / model / config / redaction / evaluation；
  2. **改接口搬**：fold / approval / facts / audit / api 骨架 / UI 外壳；
  3. **不能搬**：session / runner / executor / planner / router / plancheck / repair，以及 plan/step 事件词汇。

**唯一要防的**：把 plan-first 的词汇一起搬进新 loop，plan-first 会借尸还魂。

---

## 4. 文档地图

| 文档 | 作用 | 维护者 | 变更规则 |
|---|---|---|---|
| [`README.md`](README.md) | 入口、阅读顺序、权威优先级 | 架构 owner | 方向变化时更新 |
| [`decisions.md`](decisions.md) | 决策台账（D-V9-xxx） | 架构 owner | 新增决策必须追加，不删旧条目 |
| [`s1.md`](s1.md) | S1 实施规格与验收 | 技术 lead | 范围变更需 ADR |
| [`lite.md`](lite.md) | Harness/Profile/Adapter 架构、接口、复用边界 | 技术 lead | 接口变更需 ADR + 合约测试 |
| [`ai-playbook.md`](ai-playbook.md) | AI 开发行为约束 | 架构 owner | 每次事故/漂移后补规则 |
| [`glossary.md`](glossary.md) | 统一语言 | 架构 owner | 新术语先登记再使用 |
| [`target-state.md`](target-state.md) | 目标态参考 | 架构 owner | 只做方向，不做 S1 任务书 |

外部参考：

- [`../../docs/Agent Roadmap/`](../../docs/Agent%20Roadmap/)：哲学参考，重点是 03（ReAct/厚度）、07（控制面/工具网关）、11（错误）、12（护栏）、14（可观测）、15（评测）、18（薄厚与移除）；
- [`../../docs/jagent-v8-constitution.md`](../../docs/jagent-v8-constitution.md)：V8 历史约束，不是 V9 规范。

---

## 5. 防止 AI 幻觉的硬规则

1. **先读后写**：改 V9 代码前，必须读 `decisions.md` + `s1.md` + 相关模块的 `lite.md` 章节。
2. **不把目标态当现状**：`target-state.md` 的 Phase 1/2/3 不是 S1；S1 只认 `s1.md`。
3. **不发明需求**：文档没写、`decisions.md` 没登记的能力，默认不做；先问/先记 ADR。
4. **不跨阶段**：Phase 2/3 的模块只能留接口，不能实现。
5. **一个事实一个来源**：Run 状态看事件/fold；产物看 Artifact；策略看 PolicyDecision；不要用聊天记录当事实。
6. **模型不判定**：模型可以建议，不能签发 pass/fail；判定走断言/评测/策略。
7. **不绕过 Tool Gateway**：网络、文件、命令、写操作都走工具；Runtime 不直接 IO。
8. **不引入 plan-first**：`plan.frozen` / `executor` / 计划步骤不是 V9 概念。
9. **不做 V8 兼容层**：V8 API/事件不兼容；不做双写、不做双路径。
10. **冲突即停**：文档冲突/代码冲突/需求不清，先记录到 `decisions.md` 或 ADR，不要猜。
11. **完成定义**：代码 + 合约 + 测试 + 审计/回放 + 文档 + ADR，缺一不算完成。
12. **为移除而构建**：新增组件必须写明"何时可以删"（`D-V9-022`）。

---

## 6. 变更流程

```text
提案（问题/目标/非目标）
  → decisions.md 登记 D-V9-xxx
  → ADR（若跨模块/跨阶段）
  → 更新 s1/lite/glossary
  → 实现 + 合约测试
  → 验收（s1 的 exit criteria）
  → 更新文档状态
```

- 任何跨层接口变更：先 ADR，再改 `lite.md`，再改代码。
- 任何范围变更：先改 `s1.md`，再改代码。
- 任何新术语：先改 `glossary.md`，再在文档/代码使用。
- 文档变更与代码同一 commit；不允许“代码先行、文档后补”超过一个切片。

---

## 7. 当前状态

| 项 | 状态 |
|---|---|
| V8 运行实现 | **已停止**；代码作为复用素材与行为参考 |
| V9-Lite 设计 | 本目录（2026-12-06 修订：ReAct、单轨、通用 profile） |
| V9-Lite 代码 | 未开始；从 V8 分档复用 |
| S1 | 未开始 |
| 数据迁移 | 不做；V8 数据归档只读，V9 用 `data/v9` |
| V8 兼容 | 不做 |

> 下一步：按 [`s1.md`](s1.md) 的 S1-00…S1-09 任务切片实施；每个切片先写 ADR/接口，再写代码。

---

## 8. 接手第一小时（给下一个接手的人）

按顺序做，不跳：

1. 读 `README.md` → `decisions.md` → `s1.md` → `lite.md`（约 40 分钟）；
2. 看 `lite.md` §9 的复用三档，对照 V8 代码确认哪些能搬、哪些删（约 10 分钟）；
3. 跑一遍门禁：`uv run pytest tests -q`、`npm run build`（ui-admin），确认基线绿（约 10 分钟）；
4. 从 `s1.md` 的 **S1-00** 开始：先把复用清单落成代码所有权，不要先写 loop；
5. 写完每个切片，更新 `s1.md` 的状态并在 `decisions.md` 记偏差。

**接手时不要做**：

- 不要恢复 plan-first（`plan.frozen` / `executor` / step 词汇）；
- 不要新建 `apps/` 或 API Test App；
- 不要并行维护 V8、不要做 V8 兼容/迁移；
- 不要先做 UI 再补 loop；先让 `POST /runs` 能跑通一个通用任务。

**当前默认边界**（D-V9-023）：OTel 只留结构；无 token 流；会话串行。
