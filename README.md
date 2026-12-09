# JAgent

**PES 三段式 Agent 后端：一句话 → 一次冻结的计划 → 确定性执行 → 收口并写回。**

> 单用户、本地运行，默认只监听 `127.0.0.1`。没有鉴权，不要把服务直接暴露到公网。

---

## 一、为什么是 PES

ReAct 让模型在每一步决定"接下来干什么"。代价是三条：轮数不可控、同一输入走出不同工具路径、
线上问题无法回放。

PES 把「想」和「做」在时序上分开：

| 阶段 | 谁在干活 | 模型调用 |
|---|---|---|
| **Planning** | LLM 从能力矩阵里选能力、填槽位、声明依赖 | **1 次** |
| **Execute** | 框架按拓扑顺序执行工具；审批挂起；失败按阈值承诺处置 | **0 次** |
| **Summarize** | LLM 收口结论与理由（至少一条必须引用已通过的步） | **1 次** |

一次请求固定 **2 次模型调用**，与任务数无关。执行阶段零模型调用，由不变量 I5 卡住。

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
| **执行面** | `src/jagent/pes/harness/` | 事件库、fold、Writer、执行器、验证、沙箱、工具注册 |
| **外部适配** | `src/jagent/pes/adapters/` | MCP 工具接入（同花顺 fuyao 等） |

依赖方向单向：`编排 → 执行面 → 适配`。`harness/` 不认识编排模块（`tests/v9` 有守卫）。

### 2.2 能力矩阵

Planning **只**看得见能力的四个字段：`name` / `when_to_use` / `input_schema` / `output_schema`。
工具名、命令模板、鉴权方式一律不下发 —— 这是防"模型照着工具 Schema 编数据"的核心手段。

能力由 Provider 生成，加能力不改内核：

| Provider | 来源 | 说明 |
|---|---|---|
| `LocalToolProvider` | 内置工具 | `fs.read/list/write/delete`、`shell.exec` |
| `McpToolProvider` | 一个 MCP 服务 | 目前接入同花顺 `meta`(2) + `a_share`(21) |
| `DirectoryProvider` | `data/pes/providers/<n>/capabilities.toml` | 外置能力包，运维/业务侧自助 |
| `SubAgentProvider` | 专业型子 Agent | **扩展口**：`paradigm="agent"`，接入时编排层无需改动 |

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

一次请求的全部事实都在 append-only 事件账本里；状态由投影得出；重放零模型调用。

| ID | 不变量 |
|---|---|
| I1 | 计划修订有界：`plan.frozen` + `plan.revised` ≤ `max_revisions+1` |
| I2 | 每个失败步都有 `commitment.decided` |
| I3 | 三段严格有序、各一次且成对 |
| I4 | 请求级状态隔离：每个请求自己的 fold 视图 |
| I5 | **执行阶段零模型调用** |
| I6 | 计划含副作用能力 ⇒ 必须有 `writeback.committed` |
| I7 | 能力白名单以**冻结快照**为准，不查实时注册表 |
| I8 | 同一事件流重放两次逐字节相同 |
| I9 | 结论至少一条理由为 `sourced` 且指向已通过的步 |
| I10 | 写回 target ∈ `content_status` / `kv/<ns>` |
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
| GET | `/healthz` | 健康检查 |

## 六、配置

- `.env`：`LLM_BASE_URL / LLM_API_KEY / LLM_MODEL_NAME`（或 `JAGENT_LLM_*`）、`JAGENT_MCP_API_KEY`；
- `JAGENT_HOST / JAGENT_PORT`：绑定地址与端口（默认 `127.0.0.1:8021`）；
- `JAGENT_DATA_DIR`：事件库、产物、工作区、记忆的位置（默认 `data/pes`）；
- `src/jagent/pes/config/`：`budget.toml`、`protect.toml`（高危目标）、`mcp.toml`（MCP 服务清单）、`redact.toml`（脱敏）。
  缺任一必需文件即拒绝启动。

## 七、页面产品行为（`ui-admin/`）

> **对接状态（重要）**：前端代码**本轮未改动**，它调用的仍是旧版 `/api/sessions`、`/api/runs/*`、
> `/api/knowledge`、`/api/skills`、`/api/environments`。当前后端只提供上表的 `/requests` 系列，
> **因此页面暂时不能开箱对接**。下表的"产品行为"是页面的**设计意图**，不是"已可用"的声明。
> 映射方案见 §7.2。

### 7.1 页面

| 页面 | 路由 | 产品行为 |
|---|---|---|
| 概览 | `/` | 展示最近任务与运行概况；入口是"新建任务" |
| 任务列表 | `/tasks` | 列出会话型任务，显示最后状态与时间 |
| 新建任务 | `/tasks/create` | 一句话输入；提交后跳转到该任务的详情 |
| 任务详情 | `/tasks/{sessionId}` | 对话流：用户输入、澄清追问、最终结论；可继续追问 |
| 运行列表 | `/runs` | 跨任务列出每次运行及其终态（完成/失败/等待人工） |
| 运行详情 | `/runs/{runId}` | 四个只读视图：**结论 / 证据 / 过程 / 导出**；等待人工时可当场批准或拒绝 |
| 被测环境 | `/environments` | 配置被测目标与凭据（旧产品的领域概念） |
| 知识档案 | `/knowledge` | 按环境维护的条目式知识，供 Agent 检索 |
| 技能 | `/skills` | 安装/卸载 `SKILL.md` 形式的技能包 |
| 日志 | `/logs` | 服务端日志的实时流（SSE）与历史 |
| 设置 | `/settings` | 外观、关于、运行配置的只读展示 |

### 7.2 页面 ↔ PES 接口映射（待实施）

| 页面需要 | 旧接口 | PES 对应 |
|---|---|---|
| 任务=会话 | `/api/sessions`、`/chat` | `POST /requests` + `session_id` |
| 任务详情对话流 | `/api/sessions/{id}/messages` | `GET /requests/{id}` + `events` 投影 |
| 运行列表 | `/api/runs` | 需新增 `GET /requests`（**当前缺**） |
| 运行详情四视图 | `/api/runs/{id}/{verify,timeline,console,export}` | `GET /requests/{id}`、`/trace`、`/events` |
| 等待人工 | `POST /runs/{id}/decision` | `POST /requests/{id}/decision`（已对齐） |
| 澄清追问 | `/chat` 续轮 | `POST /requests/{id}/answer` |
| 日志流 | `/api/logs/stream` | **当前缺**（`logsink` 未接） |
| 技能/知识/环境 | 同名 `/api/*` | **当前缺**（内核已具备，未接 HTTP） |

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
   ├─ harness/            执行面（事件库、fold、Writer、执行器、验证、沙箱、注册表）
   └─ adapters/           MCP 接入

tests/v9/                 验收回归 + 契约一致性守卫
docs/                     PES 设计与审查文档（见 docs/README.md）
ui-admin/                 前端（未改动）
data/                     运行时数据（gitignored）
```

## 九、门禁

```bash
uv run pytest tests -q
uv run ruff check src tests scripts
uv run mypy src/jagent
uv run python scripts/check_craftsmanship.py
```

## 十、安全边界

- 不可逆操作（`fs.delete`、`shell.exec`）挂起等人工确认；拒绝与取消都落事件、真的停；
- 沙箱防误操作、不防恶意：解释器参数之类绕过挡不住；
- 凭据只在服务端 `.env` / 数据目录，页面永远显示掩码；日志与事件按规则脱敏；
- 事实字段由框架填，模型只产文本；模型措辞仍可能出错，请对照事实；
- 单用户本地：没有鉴权、限流与多租户。

## 十一、文档

见 [docs/README.md](docs/README.md)。许可：[MIT](LICENSE)。
