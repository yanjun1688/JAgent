# JAgent

**PES 三段式 Agent 后端：一句话 → 一次冻结的计划 → 确定性执行 → 收口并写回。**

> 单用户、本地运行，默认只监听 `127.0.0.1`。没有鉴权，不要把服务直接暴露到公网。

## 快速开始（本地自托管 v1.0）

- **统一工作台**：单轮对话与多轮自主任务（Job）合一，支持 GFM Markdown 渲染、实时进度与 SSE 追踪、工作区连续追问、以及「工具与 MCP」单服务启停/编辑/连通性测试。
- **Windows 一键启动**：
  ```powershell
  .\scripts\start_local.ps1          # 启动 PES 后端 (8021) + 前端工作台 (5273)
  .\scripts\start_local.ps1 -WithEgo # 额外拉起 ego-mcp 浏览器工具 (8932)
  ```
- **macOS / Linux 一键启动**：
  ```bash
  ./scripts/start_local.sh
  ```
- **Docker Compose（仅本机回环访问）**：
  ```bash
  docker compose up -d --build       # 浏览器访问 http://127.0.0.1:8021
  ```

---

## 一、为什么是 PES

ReAct 让模型在每一步决定"接下来干什么"。代价是三条：轮数不可控、同一输入走出不同工具路径、
线上问题无法回放。

PES 把「想」和「做」在时序上分开：

| 阶段 | 谁在干活 | 模型调用 |
|---|---|---|
| **Planning** | LLM 从能力矩阵里选能力、填槽位、声明依赖 | **1–2 次**（大目录先做一次轻量选择） |
| **Execute** | 框架按拓扑顺序执行工具；审批挂起；失败按阈值承诺处置 | **0 次** |
| **Summarize** | LLM 收口结论与理由（至少一条必须引用已通过的步） | **1 次** |

小目录一次请求固定 **2 次模型调用**，与任务数无关。能力数超过
`tool_disclosure_threshold`（默认 50）时，Planning 先多调用一次轻量选择器，再只展开候选能力的
完整 schema。执行阶段零模型调用，由不变量 I5 卡住。

## 二、架构

```text
                POST /requests
                      │
            ┌─────────▼──────────┐
            │   AgentContext     │  请求级容器：request_id / session_id / stage / budget
            └─────────┬──────────┘
                      │
   ┌──────────────────┼──────────────────┐
   │ Stage 1 Planning │ Stage 2 Execute  │ Stage 3 Summarize
   │                  │                  │
   │ 能力矩阵投影      │ 拓扑排序          │ 事实包 → 结论
   │ LLM 拆任务        │ Executor.run_step│ LLM 收口
   │ 6 项契约校验      │ 审批 → 挂起       │ 写回系统
   │ 冻结 + 快照       │ 失败 → 承诺策略   │ summary/writeback
   └──────────────────┴──────────────────┘
                      │
   底座：事件账本 · 投影 · 产物 · 三级记忆 · 能力注册 · 沙箱
```

### 2.1 三层目录

| 层 | 位置 | 职责 |
|---|---|---|
| **编排层** | `src/jagent/pes/*.py` | 三段式、能力矩阵、承诺策略、记忆、写回、HTTP |
| **执行面** | `src/jagent/pes/harness/` | 事件库、Writer、执行器、验证、产物库、沙箱、工具注册 |
| **子代理层** | `src/jagent/pes/subagents/coderunner/` | 临时沙箱长任务代码执行子 Agent（`CodeRunner` / `ExecutionEnv` / `LocalEphemeralEnv`） |
| **外部适配** | `src/jagent/pes/adapters/` | MCP 工具接入（同花顺 fuyao 等） |

依赖方向单向：`编排 → 执行面 → 适配`。`harness/` 不认识编排模块（`tests/v9` 有守卫）。

### 2.2 能力矩阵

Planning **只**看得见能力的四个字段：`name` / `when_to_use` / `input_schema` / `output_schema`。
工具名、命令模板、鉴权方式一律不下发 —— 这是防"模型照着工具 Schema 编数据"的核心手段。

超过 `tool_disclosure_threshold`（默认 50）时启用**渐进式工具披露**：Planning 先看轻量索引
（只有 `name` 与截断的 `when_to_use` 摘要，不含 schema）。选择器最多选
`tool_disclosure_max`（默认 12）个名字，服务端只接受完整目录中精确存在的名字。Planner 最终看到
核心能力（`local` / `subagent` / `bounded`）加上被选中能力的完整四字段。索引摘要经过净化与
不可信数据围栏，单条截断长度由 `tool_disclosure_summary_chars` 控制。**披露只是提示词裁剪，不是
权限边界**：`check_draft`、引用校验、冻结快照与执行仍以完整目录为准。小目录保持原行为，不增加调用。
选择调用记入 `model.called`（`purpose="tool_select"`），使用真实 token 记账；被拒重试会并入草案
点名的合法能力，重规划会并入旧计划能力且在选择器失败时退回核心能力集，不回落全量 prompt。

能力由 Provider 生成，加能力不改内核：

| Provider | 来源 | 说明 |
|---|---|---|
| `LocalToolProvider` | 内置工具 | `fs.read/list/write/delete`、`shell.exec` |
| `McpToolProvider` | 一个 MCP 服务 | 目前接入同花顺 `meta`(2) + `a_share`(21) |
| `DirectoryProvider` | `data/pes/providers/<n>/capabilities.toml` | 外置能力包，运维/业务侧自助 |
| `SubAgentProvider` | 专业型子 Agent | 已接入 `code_runner`（`paradigm="agent"`，独立临时沙箱写-跑-修，默认不可逆需审批） |

### 2.3 计划有界（阈值承诺）

计划冻结后**不是不可变**，而是**有界可变**。失败时按损伤深度决策：

```text
damage = 失效下游步数 / 总步数
threshold = repair_threshold × 并行宽度

瞬时错误          → RETRY（同参数，≤2 次）
damage ≤ threshold → REPAIR（只重跑本步+下游）
damage >  threshold → REPLAN（整计划重写，≤max_revisions 次）
确定性/权限        → ESCALATE（人工）或 ABANDON
```

每次修订都落 `plan.revised`（含 `damage` / `invalidated[]`），所以**修订之后仍然可回放**。

### 2.4 事件与不变量

一次请求的全部事实都在 append-only 事件账本里；状态由投影得出；重放零模型调用。`STEP_FINISHED.observations` 保持 8KB / 256 节点有界，跨步绑定通过 `data_artifact_id` 从 `ArtifactStore` 读取全量无损 `data`。

| ID | 不变量 |
|---|---|
| I1 | 计划修订有界：`plan.frozen` + `plan.revised` ≤ `max_revisions+1` |
| I2 | 每个失败步都有 `commitment.decided` |
| I3 | 三段严格有序、各一次且成对 |
| I4 | 请求级状态隔离：每个请求自己的投影视图 |
| I5 | **执行阶段零模型调用** |
| I6 | 计划含副作用能力 ⇒ 必须有 `writeback.committed` |
| I7 | 能力白名单以**冻结快照**为准，不查实时注册表 |
| I8 | 同一事件流重放两次逐字节相同 |
| I9 | 结论至少一条理由为 `sourced` 且指向已通过的步 |
| I10 | 写回 target ∈ `content_status` |
| I11 | `bounded` 能力内的模型调用 ≤ `max_iterations` |

### 2.5 记忆与写回

| 级别 | 键 | 生命周期 | 存储 |
|---|---|---|---|
| 请求级 | `request_id` | 用完即释放 | 进程内，不落库 |
| 会话级 | `session_id` | 跨请求多轮 | SQLite `mem_session` |
| 共享级 | `namespace` | 跨 Agent 知识 | SQLite `mem_shared` |

写回在 `completed` 之前必须完成：业务状态进 `writeback` 表，并可回灌共享记忆。

## 三、一次请求长什么样

```text
POST /requests
 1 run.started → 2 context.created → 3 stage.started{planning} → 4 model.called
 5 plan.proposed → 6 plan.frozen → 7 stage.finished{planning}
 8 stage.started{executing}
 9 step.started(t1) → 10 artifact.written → 11 step.finished → 12 step.verified
13 approval.requested(t2 删除) → 14 run.suspended          ← 不可逆操作挂起
   （人工）15 approval.received → 16 approval.resolved → 17 run.resumed
18 step.started(t2) → 19 artifact.written → 20 step.finished → 21 step.verified
22 stage.finished{executing}
23 stage.started{summarizing} → 24 model.called → 25 summary.rendered
26 writeback.committed → 27 stage.finished{summarizing} → 28 run.completed
```

## 四、快速开始

前置：Python 3.11、[uv](https://docs.astral.sh/uv/)、Git。Windows 上还需要 Git for Windows 自带的 bash。

```bash
uv sync
uv pip install -e . --no-deps      # src 布局：让 `python -m jagent.pes` 找到包
cp .env.example .env               # 填 LLM_BASE_URL / LLM_API_KEY / LLM_MODEL_NAME
uv run python -m jagent.pes        # http://127.0.0.1:8021
```

不配置模型也能起：Planning 走规则兜底，Summarize 走模板，主链路不断。

```bash
curl -s localhost:8021/healthz
curl -s "localhost:8021/capabilities?view=planner" | head -c 400
curl -s -X POST localhost:8021/requests \
  -H 'content-type: application/json' \
  -d '{"text":"在 workspace 新建 demo.txt 写入 hello，然后删除它"}'
```

## 五、HTTP 接口

| 方法 | 路径 | 用途 |
|---|---|---|
| POST | `/requests` | 发起一次三段式；同步返回终态或 `waiting_human` |
| GET | `/requests/{id}` | 状态、三段进度、步骤、结论、写回 |
| GET | `/requests/{id}/trace` | 阶段/步骤时间线（人看） |
| GET | `/requests/{id}/events` | 原始事件流（回放/排查） |
| POST | `/requests/{id}/decision` | 人工批准/拒绝，恢复执行 |
| POST | `/requests/{id}/answer` | 回答澄清，继续同一请求 |
| POST | `/requests/{id}/cancel` | 取消 |
| GET | `/capabilities?view=planner\|human` | 能力矩阵两种视图 |
| GET | `/sessions/{id}/memory` | 会话级记忆 |
| GET | `/requests/{id}/writeback` | 写回内容 |
| GET | `/requests/{id}/artifacts/{aid}` | 读取该请求落账的产物正文与 MIME（含 `CodeRunner` 报表与轮次账本） |
| GET | `/healthz` | 健康检查 |

### 5.1 兼容层（前端在用）

上面是 PES 的原生接口。前端还依赖一组**旧形状**的接口，由 `pes/compat.py` 映射实现：
`POST /chat`、`POST /runs/{id}/decision`、`POST /runs/{id}/cancel`、`GET /runs/{id}`、
`GET /api/runs`、`GET /api/runs/{id}/{console,verify,export}`、`GET /api/sessions`、
`POST /api/sessions`、`GET /api/sessions/{id}/messages`、`GET /api/logs`、`GET /api/logs/stream`。
明细见 §7.2；`/api/environments` 映射 MCP 服务，`/api/knowledge` 映射能力清单，`/api/skills` 返回空形状（PES 无对应概念）。

### 5.2 宏观多轮 Job（E5 一期）

一个 **Job** 固定一个原始目标，串行跑有界个 **Epoch**；每个 Epoch 都是完整的普通 PES Run。
`Budget.max_epochs`（默认 3）是硬上限。一期只有同步、单进程、单活跃 Epoch，不使用 SSE/后台 worker。

| 方法 | 路径 | 用途 |
|---|---|---|
| POST | `/jobs` | 创建并同步驱动 Job；返回 `active / waiting_human / completed / blocked / failed / cancelled` |
| GET | `/jobs/{id}` | Job 投影：原始目标、Epoch、Checkpoint、决策、成本、当前状态 |
| POST | `/jobs/{id}/decision` | 把审批转给当前 Epoch；恢复的是同一个 Run/Epoch |
| POST | `/jobs/{id}/answer` | 回答当前 Epoch 的澄清；不新开 Epoch |
| POST | `/jobs/{id}/cancel` | 取消当前 Epoch 并落 Job `cancelled` |

Job 事件是 `job.started / job.epoch_started / job.checkpoint / job.decided / job.finished`，只带
`job_id` 不带 `run_id`。Epoch 结束只产生该 Run 的 `run.completed`；Job 只由 `job.finished` 收口。
每个 Epoch 完成时从 Run 事件确定性构建 **Task Checkpoint**（摘要、证据引用、产物 sha256、digest），
下轮 Planning 只收到经 `checkpoint` 不可信围栏注入的有界上下文与 `next_focus` 提示；原始目标不改写。
继续决策器独立调模型（`model.called{purpose:"job.decide"}`），只允许 `done / continue / blocked`；
`done` 必须引用当前 Checkpoint 中真实存在的 `step:<id>` 或 `artifact:<id>`，否则 Job 显式失败。
达到 `max_epochs` 仍想继续 → `failed(max_epochs_exhausted)`。同一 Job 的 Epoch 共享
`jobs/<job_id>/ws` 工作区并使用 `job:<job_id>` 会话作用域。

一期恢复边界：审批/澄清后可继续同一 Epoch；Epoch 之间可凭持久事件继续。**执行中进程崩溃不自动重放该
Epoch**（副作用安全优先），后台 worker、SSE、并发 Job 与累计 token 硬预算留给二期。

### 5.3 长任务记忆（E5 记忆 Wave 1–3）

Job Epoch 现在关闭通用 session memory 的读写（`RequestSpec.use_session_memory=False`），不再把
`last_conclusion` 当任务状态。Job 改用独立的 `pes/job_memory/` 包：

- **Task State**：从 `JobView` 的 Checkpoint/决策确定性重算的结构化账本，含 epoch 限定证据引用
  （`epoch:<n>/step:<id>`）、产物 sha256 索引、失败尝试、副作用账本、决策记录与 Rollup 摘要；不存长正文，
  不作为第二份事实源。
- **动作级累计证据**：passed step 记录脱敏、限长的 `args_excerpt`（优先短标识字段，如写入 path）与
  `args_digest`。新运行由 Executor 在参数绑定/类型对齐后写入 `bound_args_excerpt/digest`，Checkpoint
  优先采用并标 `args_source:"bound"`；旧事件回退声明参数并标 `"declared"`。`effect_key` 是
  `sha256(tool, args_digest, artifact_ids)` 的工具中性动作身份（仅用于去重指标，不代表语义名称）。
  `Summary.scope` 区分 `request` 与 `epoch_delta`：Job Epoch 只报告本轮事实，模板/提示均显式限定；
  Evidence Index / Rollup prompt 以累计通过动作及实际参数摘要为主要事实入口。旧 Checkpoint 缺字段兼容，
  digest 不重写。
- **统一决策证据域**：`DecisionEvidenceScope` 区分累计真实证据与当前 Epoch 新证据。decider 可以引用
  所有已提交的旧 Epoch 证据与产物；裸 `step:t1` 只指当前 Epoch；`done` 必须引用至少一条当前 Epoch 证据。
  非法决策在 `job.finished.decision_error` 记录 `code`、`invalid_refs`、有限 `reply_excerpt`，终态仍是
  `invalid_job_decision`。
- **Context Pack**：`assemble_context_pack()` 按优先级拼接有界文本（最近决策/next_focus、副作用、
  已验证证据索引、失败尝试、产物索引、Rollup 历史、最新 Epoch 细节），总长不超过 `job_context_chars`
  （默认 12000）。同一事件流装配结果逐字节一致；经现有 `<checkpoint>` 围栏注入 Planning 与决策器。
- **Rollup Checkpoint**：未压缩叶子超过 `job_rollup_after_epochs`（默认 3）时压缩旧叶子；优先调用
  模型生成带真实证据引用的摘要（`generated_by:"llm"`），模型不可用/输出非法/引用不成立时回退确定性模板
  （`"template"`）。模型调用以 `model.called{purpose:"job.rollup"}` 记账。同一 level 的顶层 Rollup 超过
  阈值时按“同级合并”生成上一级，顶层节点数保持 O(log n) 而非线性增长；高级 Rollup 仍只从原始叶子
  Checkpoint 素材生成，校验 `level`、连续覆盖、source digest、引用与 prior 链。旧叶子、事件、产物全部保留。
- **按需回查**：`retrieve_evidence(view, "epoch:<n>/step:<id>" | "artifact:<id>")` 从旧叶子 Checkpoint
  取观测摘录/产物元数据，不把旧细节常驻 prompt。
- 隔离：`Job` 记忆只在 `job:<job_id>` 的 Job 事件/Checkpoint 上工作；普通对话 session memory 的
  读写保持原语义。Job 最终结果向用户会话回写仍属于后续工作，当前不会把 Job 工作态自动灌入长期对话记忆。
- **长任务记忆离线评测**：`evals/job_memory/cases.json` + `scripts/run_job_memory_eval.py`，独立
  `JobMemoryCase`/runner 复用 `EvalReport` 与 compare。场景覆盖旧 Epoch 引用、伪造引用拒绝、绑定参数与
  effect 去重、LLM Rollup 引用、密钥脱敏；`EvalCaseResult.metrics` 记录 epochs、决策错误、rollup、
  args_source、effect 重复、summary scope、token 等指标。当前离线 5/5。

### 5.4 用户对话记忆压缩

普通用户请求的 session memory 仍保存 `last_conclusion/last_request`，并新增独立滚动压缩表
`conversation_memory`（`PesState.conversation_get/put`，与 `mem_session`、Job 记忆分开）：

- 原始对话仍是 EventStore 真相；`conversation_memory.py` 从 `context.created.text` + 完成轮
  `summary.rendered.conclusion` 投影完成轮。派生缓存只含滚动摘要、模型提取的用户事实/偏好、压缩水位
  `through_seq`。
- 保留最近 `conversation_recent_turns`（默认 4）轮原文；不在窗口内的待压缩旧轮达到
  `conversation_compact_after_turns`（默认 12）或 `conversation_compact_chars`（默认 4000）时，在
  该轮 Summarize 阶段调用模型压缩，记 `model.called{purpose:"conversation_compact"}`。失败/非法输出不覆盖
  旧记忆、不影响主请求完成。
- `_memory_digest()` 注入：旧 `last_conclusion/last_request` 行 + 派生的滚动摘要 + 用户 facts/preferences +
  尚未压缩的最近对话原文；总长受 `conversation_memory_chars`（默认 12000）限制，仍走 `<memory>` 不可信围栏。
- Job Epoch 用 `use_session_memory=False`，既不读也不写这套对话压缩表；普通用户 session 独立。

## 六、配置

- `.env`：`LLM_BASE_URL / LLM_API_KEY / LLM_MODEL_NAME`（或 `JAGENT_LLM_*`）、`JAGENT_MCP_API_KEY`；
- `JAGENT_HOST / JAGENT_PORT`：绑定地址与端口（默认 `127.0.0.1:8021`）；
- `JAGENT_DATA_DIR`：事件库、产物、工作区、记忆的位置（默认 `data/pes`）；
- `src/jagent/pes/config/`：`budget.toml`、`protect.toml`（高危目标）、`mcp.toml`（MCP 服务清单）、`redact.toml`（脱敏）。
  缺任一必需文件即拒绝启动。`budget.toml` 的 `tool_disclosure_threshold` / `tool_disclosure_max` /
  `tool_disclosure_summary_chars` 控制渐进式工具披露；`max_epochs` 控制 Job 的 Epoch 硬上限；
  `job_context_chars`（默认 12000）、`job_rollup_after_epochs`（默认 3）控制长任务记忆预算与
  Rollup 触发；`conversation_recent_turns`、`conversation_compact_after_turns`、`conversation_compact_chars`、
  `conversation_memory_chars` 控制对话压缩；缺失或非法值拒绝启动。

## 七、页面产品行为（`ui-admin/`）

> **对接状态：已接线，前端零改动。** 后端在 HTTP 边界加了一层形状适配
> （`src/jagent/pes/compat.py`），把 PES 的请求视图映射成前端已依赖的字段名，
> 并直接托管 `ui-admin/dist`（含深链回落）。内核仍是 PES 三段式，这一层只做投影与改名。
>
> **未接线的一块**：`/api/skills` 在 PES 里没有对应概念（技能包是旧产品的机制），接口返回空形状，
> 页面显示空态。要真用它，得在 PES 里定义"技能 = 一组能力的预设组合"，不在本轮范围。
>
> **环境**已按「MCP 服务 + 凭据」映射：一个环境 = 一个 MCP 服务，凭据决定它能不能用，
> 增删改与启停都会落盘并**立即重建能力矩阵**（不用重启）。
> **知识**已按「能力清单」映射：一章 = 一个 Provider，内容是该来源下每个能力的用途与槽位。

### 7.1 页面

| 页面 | 路由 | 产品行为 |
|---|---|---|
| 概览 / 对话 | `/` | 一句话输入 → 需要澄清时给可选项 → 需要人工时给批准按钮 → 给出结论与事实块 |
| 任务列表 | `/tasks` | 按会话聚合的请求列表，显示轮数、最后时间、标题 |
| 新建任务 | `/tasks/create` | 输入目标；提交后跳转该会话 |
| 任务详情 | `/tasks/{sessionId}` | 对话流（user / agent 交替）+ 事实块；可继续追问 |
| 运行列表 | `/runs` | 跨会话列出每次请求及其终态（5s 轮询） |
| 运行详情 | `/runs/{runId}` | **三段式运行台**：阶段环（计划/执行/收口）、步骤状态、事件流向、结论；等待人工时当场批准或拒绝 |
| 日志 | `/logs` | 服务端日志历史 + SSE 实时流 |
| 设置 | `/settings/*` | 外观、关于（`/healthz` 健康检查、能力数、模型名） |
| 被测环境 | `/environments` | **MCP 服务 + 凭据**：列出每个服务、维护端点与 key、启用/停用；改完立刻影响可用工具 |
| 知识档案 | `/knowledge` | **能力清单**：索引页给出"会什么"，每章一个 Provider，列出能力用途与槽位 |
| 技能 | `/skills` | **空态**（PES 无"技能包"概念） |

### 7.2 页面 ↔ PES 映射（已实现）

| 页面需要 | 前端调用 | PES 实现 |
|---|---|---|
| 一句话入口 | `POST /chat` | 新请求 → `pipeline.handle`；若该会话上一请求在等澄清 → `pipeline.answer` |
| 澄清回答 | `POST /chat {answers}` | 合并进文本后走 `answer` |
| 人工批准/拒绝 | `POST /runs/{id}/decision` | `pipeline.decide`；`approval_id` 缺省时由后端取未决审批 |
| 取消 | `POST /runs/{id}/cancel` | `pipeline.cancel` |
| 运行摘要 | `GET /runs/{id}` | `compat.run_view`（状态/步骤/证据计数/待批项） |
| 运行列表 | `GET /api/runs` | `compat.runs_page`（事件流按请求聚合） |
| 运行台 | `GET /api/runs/{id}/console` | `compat.console_view`（三段 phases、步骤、事件流向、终态） |
| 证据页 | `GET /api/runs/{id}/verify` | `compat.verify_view`（声称 vs 证据、一致性、问题清单） |
| 导出 | `GET /api/runs/{id}/export` | `compat.export_view`（一页纸 + 事件清单） |
| 任务列表 | `GET /api/sessions` | `compat.sessions_page`（`session_id` 聚合） |
| 对话流 | `GET /api/sessions/{id}/messages` | `compat.messages_page`（用户原文 + 结论 + 事实块 + 文档正文） |
| 日志 | `GET /api/logs`、`/api/logs/stream` | `pes/logs.py` 环形缓冲 + SSE |
| 被测环境 | `GET/POST/PUT/DELETE /api/environments`、`/activate`、`/deactivate` | `pes/environments.py`：MCP 服务清单 + 凭据（`data/environments.json`），改完 `app.reload()` 重建能力矩阵 |
| 知识档案 | `GET /api/knowledge`、`/api/knowledge/{env}/{chapter}`、`/api/knowledge/coverage` | `pes/knowledge.py`：能力清单 → 索引 markdown + 按 Provider 分章 + 覆盖度 |
| 技能 | `GET/POST/DELETE /api/skills` | 空形状（PES 无此概念） |
| 前端静态资源 | `/`、深链 | 托管 `ui-admin/dist`；`/runs/{id}` 按 `Accept` 区分 HTML 与 JSON |

成功的 `fs.read` 不要求模型复述原文。PES 从完整 data artifact 取回正文，以
`delivery.documents[{path, content, mime, language, bytes, truncated}]` 随 `/chat`
回复返回，并在会话历史中保留。单文件与单次交付有大小上限；超过上限或 Planner
指定 `max_lines` 时标记 `truncated=true`。工作台在回复内渲染 Markdown 表格，
JSON 自动格式化，代码按等宽代码块展示，并提供预览/源文切换与下载。

## 八、目录结构

```text
src/jagent/
├─ __init__.py
└─ pes/
   ├─ pipeline.py         三段式编排；唯一冻结/修订计划的地方
   ├─ planning.py         规则快路径 + 模型规划 + 6 项校验 + 冻结
   ├─ execute.py          拓扑执行 + 审批挂起 + 阈值承诺
   ├─ summarize.py        结论 + Reason(sourced/inferred) + 模板兜底
   ├─ capability.py       能力矩阵 + 对 Planning 的投影
   ├─ providers.py        Provider 实现（含 SubAgentProvider 扩展口）
   ├─ state.py            三级记忆 + 写回（白名单）
   ├─ projection.py       事件 → 请求视图（回放）
   ├─ wiring.py           装配 + HTTP
   ├─ contracts.py        类型 + 事件词表 + REQUIRED_FIELDS（唯一真源）
   ├─ config.py + config/ budget / protect / mcp / redact
   ├─ ports.py, llm_text.py, logsupport.py, model.py
   ├─ harness/            执行面（事件库、Writer、执行器、验证、产物库、沙箱、注册表）
   ├─ subagents/coderunner/ 临时沙箱代码执行子 Agent（contracts / env / runtime / adapter）
   └─ adapters/           MCP 接入

tests/v9/                 PES 验收回归 + 契约守卫 + CodeRunner 测试
docs/                     PES 设计与审查文档（见 docs/README.md）
ui-admin/                 前端（未改动）
data/                     运行时数据（gitignored）
```

## 九、门禁

```bash
uv run ruff check src tests scripts
uv run ruff format --check src/jagent
uv run mypy src/jagent
uv run python scripts/check_craftsmanship.py
uv run pytest tests -q
```

## 十、安全边界

- 不可逆操作（`fs.delete`、`shell.exec`、`subagent.code_runner`）挂起等人工确认；拒绝与取消都落事件、真的停；`LocalEphemeralEnv` 在独立临时目录内运行并在完结后自动销毁；
- 沙箱防误操作、不防恶意：解释器参数之类绕过挡不住；
- 凭据只在服务端 `.env` / 数据目录，页面永远显示掩码；日志与事件按规则脱敏；
- 事实字段由框架填，模型只产文本；模型措辞仍可能出错，请对照事实；
- 单用户本地：没有鉴权、限流与多租户。

## 十一、文档

见 [docs/README.md](docs/README.md)。许可：[MIT](LICENSE)。
