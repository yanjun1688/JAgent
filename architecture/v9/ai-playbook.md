# V9 AI 开发守则（AI Playbook）

> **Status: 行为约束。** AI/工程师在 V9 仓库工作前必须读本页。
> 入口：[`README.md`](README.md) · 决策：[`decisions.md`](decisions.md) · S1：[`s1.md`](s1.md) · 架构：[`lite.md`](lite.md)

---

## 0. 为什么有这份文档

AI 的上下文会漂移、会补全不存在的需求、会把“目标态”当“现状”、会把“V8 能跑”当“V9 要保留”。
本文件用**顺序、权威、边界、证据**四件事对抗幻觉。

**一句话：文档是事实来源，代码是证据，模型输出不是事实。**

---

## 1. 每次开工前（必须执行）

1. 读 [`README.md`](README.md)；
2. 读 [`decisions.md`](decisions.md)；
3. 读 [`s1.md`](s1.md) 的当前任务；
4. 读 [`lite.md`](lite.md) 的相关模块；
5. 读 [`glossary.md`](glossary.md) 的相关术语；
6. 用 5 行复述：**要做什么、不做什么、改哪些文件、验收是什么、风险是什么**。

如果 5 行复述说不清：**停，先问**，不要写代码。

---

## 2. 权威顺序

```text
decisions.md
  > s1.md
    > lite.md
      > target-state.md
        > docs/Agent Roadmap（哲学参考，不是规格）
```

- `target-state.md` 是 1–3 年参考，**不是当前任务书**；
- `docs/Agent Roadmap` 是学习材料，**不是验收标准**；
- `docs/jagent-v8-*` 是 V8 历史，**不是 V9 规范**；
- 代码与文档冲突：**停，改文档或记偏差**，不要“以代码为准”静默漂移。

---

## 3. 硬禁止

1. **禁止 plan-first**：`plan.frozen` / `step` / `executor` / `turn` / `plancheck` / `repair` 不得进入 V9。
2. **禁止新建 `apps/` 或 API Test App**；S1 只有 `profiles/generic`（`D-V9-019`）。
3. **禁止 V8 并行/兼容/双写/双路径**；V8 已停止，只做分档复用（`D-V9-016/018`）。
4. **禁止实现 S1 范围外功能**（多租户、知识库 Kernel、多 Agent Coordinator、全事件溯源平台、Eval 平台、Artifact Review）。
5. **禁止把 target-state 的 Phase 1/2/3 当 S1**。
6. **禁止在 Harness 里写领域逻辑**（pytest/OpenAPI/order 等词）。
7. **禁止模型签发 pass/fail，禁止把 `run.completed` 当成功**；判定走断言/评测/策略。
8. **禁止绕过 Tool Gateway** 做网络/文件/命令/写操作。
9. **禁止无 ADR 改跨层接口/状态机/数据表**。
10. **禁止无测试的“临时方案”**；禁止把测试当实现证据。
11. **禁止把 secret 写进事件/产物/日志/prompt**。
12. **禁止猜需求**：文档没写、决策没登记 → 停，问或记 `D-V9-xxx`。
13. **禁止把 V8 的 plan-first 词汇连同代码一起搬**；复用按 `lite.md` §9 三档执行。

---

## 4. 代码规则

### 分层

```text
api → harness → ports ← adapters
profiles → harness（只提供 prompt/工具子集）
```

- `harness/` 不 import `profiles/`、`adapters/` 具体实现、模型 SDK；
- `profiles/generic` 不写执行逻辑，不直接访问 DB/网络；
- `adapters/` 只实现 Port；
- 依赖方向用 import-linter 固化。

### 命名/语义

- 统一语言见 [`glossary.md`](glossary.md)；
- 事件名 `domain.action`（过去式/事实）；
- 状态小写 snake_case；
- 错误类型显式；不把异常当流程；
- 不写 `utils.py`、`manager.py`、`helper.py`；
- 一个模块一个变更理由。

### 复用

- 只按 `lite.md` §9 的三档复用：原样搬 / 改接口搬 / 不搬；
- 搬代码时先改词汇，再改实现；
- 每搬一个模块，补一条回归测试证明行为不变（或已按新语义变化）。

### 数据

- 表/字段必须在 `lite.md` §4 或 ADR 中有定义；
- 所有表预留 `tenant_id`（默认 `"default"`）；
- Artifact 不可变；事件 append-only；
- 不做隐式 schema 变更；迁移可回滚；
- V8 数据只读归档，不迁移（`D-V9-021`）。

### 测试

- 单元 + 合约 + 集成 + 端到端；
- 每个 Port 先写合约测试；
- 失败 case 必须可复现；
- CI 不调用真实模型；live 单独 opt-in；
- 没有测试的 PR 不合并。

---

## 5. 幻觉陷阱清单

| 陷阱 | 表现 | 纠正 |
|---|---|---|
| 把 target-state 当 S1 | “架构文档说要做多 Agent” | `decisions.md` D-V9-003/005/006：S1 不做 |
| 把 Roadmap 当规范 | “Roadmap 说要多 Agent” | Roadmap 是哲学；S1 以 `s1.md` 为准 |
| 把 API Test App 当 V9 | “S1 要生成 pytest” | `D-V9-019`：S1 是通用 ReAct，没有 App |
| 把 V8 整体搬来 | “V8 能跑，直接复制” | 按 `lite.md` §9 三档复用；plan-first 代码不搬 |
| 把 plan 改个名继续用 | “ReAct 计划器” | 没有计划器；Loop 每步由模型决定 |
| 把模型输出当事实 | “模型说完成了” | 看事件/工具结果/产物 |
| 把聊天当需求 | “我们之前讨论过” | 看 `decisions.md`；没登记就不算 |
| 把“可能”当“必须” | 自行加多租户/知识库 | S1 非目标；触发条件见 decisions |
| 把测试当证据 | “测试绿了所以架构对” | 测试只证明行为，不证明方向 |
| 把临时兼容当长期 | 保留 V8 双路径 | 破坏式替换；V8 只读归档 |

---

## 6. 一个任务的执行模板

```text
Task: S1-0x
Read: README / decisions / s1 / lite / glossary
Scope: 只做 S1-0x；不做 ...
Reuse: 原样搬 / 改接口搬 / 新写（列出文件）
Files: ...
Interfaces: ...
Data: ...
Tests: ...
Acceptance: ...
Risks/assumptions: ...
```

写代码前把这段贴进任务/PR。
**没有这段，不允许开工。**

---

## 7. 完成后（DoD）

- 代码 + 类型 + lint；
- 单测/合约/集成；
- 审计/回放；
- 失败样本；
- 文档更新（`s1.md` 状态、`lite.md` 接口、`decisions.md` 决策）；
- ADR（跨层/接口）；
- 无 S1 范围外功能；
- 无 plan-first / 无 V8 兼容 / 无双写；
- 新增组件写明"移除条件"（`D-V9-022`）。

---

## 8. 冲突/不清楚时

1. 文档冲突 → 以 `decisions.md` 为准；
2. 仍不清楚 → 写 `D-V9-xxx` 待裁决；
3. 不写代码、不猜、不“先做一版看看”；
4. 用户确认后，先改文档，再改代码。

---

## 9. AI 上下文压缩规则

- 每次长任务开始，重新读 `README` + `decisions` + 当前 `s1` 任务；
- 不依赖上一轮对话的总结；
- 把关键决策/文件路径写在任务开头；
- 文档链接优先于记忆；
- 发现上下文缺失 → 停，补读文档。

> **AI 可以忘记，文档不能。**
