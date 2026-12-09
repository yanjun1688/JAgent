# V9 术语表（Glossary）

> **Status: 权威术语。** 新术语先登记再使用；同名异义必须消歧。
> 入口：[`README.md`](README.md) · 决策：[`decisions.md`](decisions.md) · 架构：[`lite.md`](lite.md)

| 术语 | 定义 | 不要混用 |
|---|---|---|
| **Harness Core** | V9-Lite 的薄核心：Run/Iteration、ReAct Loop、Tool Gateway、Context、Sandbox、Artifact、Approval、Audit | 不要叫 Kernel（Kernel 是 target-state 概念） |
| **ReAct** | Reason + Act：模型每一步"想→做→看"，下一步由结果决定 | 不要叫 Plan-Execute |
| **Loop** | 一次 run 内的 while 循环；S1 串行、单循环 | 不要叫 Graph/Workflow |
| **Profile** | 可选的场景包：system prompt + 工具子集 + 策略默认值；**不是 UI/服务/App** | 不要叫 App（App 是旧概念） |
| **App** | 旧概念（`apps/api_test`），S1 已废弃；不要再新建 `apps/` | 不要与 Profile 混用 |
| **Adapter** | Port 的具体实现：Model（OpenAI 兼容）/ Storage（SQLite）/ Sandbox（进程）/ Knowledge（文件）/ Telemetry（Noop/OTel）；测试可用 fake 替换 | 不要叫 Plugin；Adapter 不是 Tool，也不是 Profile |
| **Task** | 用户要完成的工作单元 | 不要用 Job/Request 代替 |
| **Run** | 一次执行尝试；一个 Task 可有多个 Run；`run.completed` 只表示循环结束，不等于成功 | 不要用 Session 代替 |
| **Iteration** | 一次 ReAct 循环（reason → act → observe） | 不要用 Step 代替 |
| **ToolCall** | 一次工具调用；审批与审计的基本单位 | 不要用 Action 代替 |
| **Observation** | 工具/模型/人工的观察结果 | 不要用 Result 代替 |
| **Artifact** | 不可变产物：`final_answer/http_trace/document/patch/log` | 不要用 File/Output 代替 |
| **AuditEvent** | append-only 审计事实，存在事件库 | 不要叫 Event Sourcing 平台 |
| **Approval** | 人工审批请求/决定；对象是 ToolCall | 不要用 Confirm 代替 |
| **PolicyDecision** | 策略判定（allow/deny/approval） | 不要用 Permission 代替 |
| **Trace** | OTel 链路；高基数；补充审计，不是状态源 | 不要用 Audit 代替 |
| **Context** | 本次模型调用的输入：profile/task/对话/文档/工具/预算 | 不要用 Memory 代替 |
| **Memory** | 会话/任务记忆；S1 只留接口，不做长期记忆 | 不要用 Knowledge 代替 |
| **Knowledge** | 文档/外部检索的 Adapter；S1 不是知识库 Kernel | 不要用 RAG 代替全部 |
| **Sandbox** | 隔离执行环境；S1 进程，Phase 2 容器 | 不要用 Shell 代替 |
| **RunSpec** | 一次 run 的输入：intent/profile/tenant/budget | 不要用 Task 代替 |
| **S1** | 当前 6 周实施切片：**通用 ReAct Harness + generic profile** | 不要用 Phase 1 代替 |
| **Phase 2/3** | 后置能力：Profile/知识库/多 Agent/多租户/Eval 平台等 | 不要现在实现 |
| **target-state** | 1–3 年目标态参考，不是当前任务书 | 不要当 S1 |
| **D-V9-xxx** | 决策台账编号 | 不要用 ADR 代替 |
| **ADR-xxx** | 架构决策记录；跨层/接口变更 | 不要只写对话 |
| **Wedge** | 第一个验证场景：`generic` + 5 个通用任务 | 不要扩成“平台” |
| **Eval** | 最小评测：复用 `evaluation` + 任务集；S1 不建平台 | 不要用 LLM Judge 代替 |
| **Oracle** | 期望值/断言来源；必须可 review | 不要用模型判断代替 |
| **Harness Debt** | 为旧模型/旧任务加的、今天已成承重墙的脚手架 | 不要叫技术债（范围不同） |
| **Build to Remove** | 每个组件写明"模型变强/任务变简单时怎么删" | 不要叫可扩展性 |

---

## 禁用/慎用词

- **Kernel**：只在 `target-state.md` 使用；V9-Lite 用 `Harness Core`。
- **App**：S1 不使用；用 `Profile`。不要新建 `apps/` 目录。
- **Plan / Step / Executor / Turn / plan.frozen / step.finished**：plan-first 词汇；V9 禁止。
- **Platform**：指目标态；S1 不是平台。
- **Multi-Agent**：Phase 2；S1 只说 `agent.spawn` 接口占位。
- **Event Sourcing Platform**：S1 只有事件库 + fold；不要声称全事件溯源平台。
- **Knowledge Base**：S1 只有 Knowledge Adapter；不要声称知识库。
- **LLM Judge**：禁止用于 pass/fail；只能做辅助标注（Phase 2 再议）。
- **V8 compatible**：不存在；V8 已停止，只做代码复用，不做兼容。

---

## 命名约定

- 事件：`domain.action`，如 `run.completed`、`tool.call.finished`。
- 状态：`queued/running/waiting_human/completed/failed/cancelled`。
- 错误码：`invalid_args/policy_denied/approval_required/timeout/contract_failed/environment_unavailable`。
- Artifact 类型：`final_answer/http_trace/document/patch/log`。
- ID：`run_...`、`art_...`、`appr_...`、`tool_...`（UUIDv7 存储）。
