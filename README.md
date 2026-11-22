# JAgent

**Agent-First 任务执行引擎（v8）**：C 端用户说一句话，系统把它变成"可确认的计划"，执行后给出**可核对的执行结果**（不承诺语义正确）。Agent 拥有决策权，系统拥有强制权。

> 核心理念：**事件是真相**（append-only 事件溯源，状态由 fold 重建）、**模型只起草，代码写事实**（事实块由代码从 fold 投影写，解读由模型写且不参与判定）、**不信任自己的记忆**（结论必须可对账到事件证据）。

---

## 核心能力

| 能力 | 说明 |
|---|---|
| **多对话** | 每个对话独立会话栈（历史/槽位/审批/运行互不串线）；`POST /api/sessions` 创建、`GET /api/sessions` 列表、`/chat` 可选 `session_id` |
| **任务执行环** | 意图路由 → 计划（可澄清）→ 工具执行 → 合同/执行证据 → 交付（事实块 + 解读）；每个 run 的执行与合同证据独立可核对 |
| **事实与解读分家** | 一次回答 = **事实块**（代码写：每步做了什么/结果/成败/失败原因）+ **解读**（模型写：只写意义）。解读不参与判定、不做数字对账；模型不可用 / 空草稿 / 指令句时只给事实块 + `fallback.reason` |
| **统一 POSIX 执行底座** | shell 工具在两平台都经 `bash -c` 执行，沙箱一套 POSIX 语义（Windows 用 Git for Windows 自带的 bash） |
| **分层记忆** | L1 对话历史接线（planner/router 带最近原文）、L2 外部记忆（`memory.md` 四类条目：模型起草→用户确认→落盘→注入）、事件日志即完整情景记忆 |
| **人工闸口** | 不可逆操作挂起等批准（token 幂等、TTL 过期自动取消）；用户取消：边界取消 + 确认流 |
| **审计与验证** | `GET /api/runs/{id}/verify`：LLM 说"完成了"不算数——声称 vs 事件证据逐条核对；每步标 `contract`（合同证据）或 `execution_only`（仅执行成功），两者都不代表语义正确（D-062） |
| **可观测性** | `model.called` 事件（每轮模型调用的 token/耗时/全文落产物库）+ 后端日志出口（SSE 推流 `GET /api/logs/stream` 与兼容轮询 `GET /api/logs`；含执行链路 route → plan → step → verify → failure → run 终态，工具异常带堆栈）+ 会话/运行级指标投影（成本/效率/质量/异常） |
| **契约快照** | 计划冻结时记工具契约，派发前复核——冻结后工具被换即拒 |
| **修复闭环** | 合同后置条件失败 → LLM 提修复计划 → 确定性复核 → 未变步骤按内容复用，修复后可零模型重放 |

## 交付形状（D-060/D-061）

一次回答只有两半，谁也不检查谁：

```text
事实块（代码写）  ← 从 fold 投影排版：每步 tool/status/attempts/耗时/产物/错误/失败原因
解读（模型写）    ← 只写意义；不参与判定、不做数字对账、不贴档位
```

- **事实与措辞分家**：`Result` / 终态事件只装模板事实；模型文本只进
  `Delivery.interpretation`，随 `advice.delivered` 落事件、可重放。
- **事实永不缺席**：模型不可用 / 空草稿 / 指令句时，只投事实块 +
  `fallback{bool,reason}`（`model_unavailable` / `draft_empty` / `directive` /
  `cancelled`）；事实块不受模型影响。
- **指令句绊网**：报告解读命中"买入/必涨"等开放集词表时丢弃解读、只投事实块。
  这是绊网不是完备过滤器；真防线是审批闸门与沙箱。
- **旧控制平面已退役**：`gate/`、`Regime`、`Claim`、`Block`、`slot_render`、
  `grounding`、`gate.checked` 已从代码删除；不再有"已核验/未核验"档位。

调参在 `jagent/config/budget.toml`（进配置指纹）：`delivery_max_steps` /
`delivery_observation_chars` / `delivery_observations_chars` 控制**投递给模型的观测摘要**
能读到多少内容（不是事实块全文）；报"结果"要读到关键值，与修复 prompt 的小预算分开。
摘要超限时会出现 `…（已截断）`，完整观测仍在 `step.finished` 事件与产物里。

## 执行与语义边界（D-062）

**Harness 只保证执行可核对、边界可控、证据可追溯，不承诺回答语义正确。**
语义正确性交给工具 owner 的合同测试、用户验收或外部验收器。

- **验证只认工具合同**：`Verify` 没有 `expr`；一步只能选工具 `postconditions` 里声明的
  通用后置条件（v1：`exit_code_zero` / `observation_present` / `schema_valid` /
  `read_back_matches`），或对没有合同的 opaque 工具省略 verify。
- **三种等级**：`contract`（合同证据）/ `execution_only`（仅执行成功）/
  `not_applicable`（未执行）。工具声明了后置条件却省略 verify 会被 plancheck 拒绝；
  `execution_only` 不是跳过合同的逃生门。
- **`run.completed` 只表示执行完成**：摘要写成
  `执行完成：N/M 步；X 步有合同证据，Y 步仅执行成功`；`/runs/{id}`、`/chat`、
  `/api/runs/{id}/timeline`、`/api/runs/{id}/verify` 都带等级/计数。
- **原始返回直接给用户**：工具 `observations` 进 `step.finished`，前端用通用
  `ToolOutputCard` 展示（默认截断、可展开、纯文本转义、敏感键隐藏）；模型解读单独标
  “未校验”。MCP 默认 `opaque=true`，不要求声明 schema/postconditions。
- **证据不是语义**：`contract` 只证明合同后置条件为真，`execution_only` 只证明工具执行成功；
  两者都不代表动作符合用户请求。不可逆动作仍然必须审批，沙箱/预算/事件溯源不变。
- **旧数据不迁移**：D-062 之前的 `data/` 事件库/产物/run 数据一次性清除；I1 从 D-062 起
  对新事件生效。

## 快速开始

```bash
# 0. 前置：Python 3.11、uv、Git（Windows 上 shell 工具还需要 Git for Windows 自带的 bash）
#    Node 18+ 仅在需要构建前端面板时（见 ui/README.md）

# 1. 环境
uv sync

# 2. 配置：cp .env.example .env，填入 LLM_* 三件套（不配置则降级为模板模式，
#    诚实地拒绝复杂任务；全部变量清单见 .env.example）

# 3. 起产品（对话 → 点选项 → 确认命令 → 看结果）
uv run python -m jagent.api        # → http://127.0.0.1:8021

# 4. 全量离线测试与静态检查（CI 跑的就是这两条）
uv run pytest tests -q             # 在线 e2e 默认排除，见下
uv run ruff check jagent tests

# 5. 真实模型在线验证（花钱，opt-in）
uv run pytest -m llm tests/e2e_live -s
```

## 配置（.env）

复制 `.env.example` 为 `.env` 并按需填写；完整变量清单与默认值见该文件。要点：

- `LLM_BASE_URL / LLM_API_KEY / LLM_MODEL_NAME`（或 `JAGENT_LLM_*` 前缀）：OpenAI 兼容协议的模型端点；
- `JAGENT_DATA_DIR`：数据根（事件库/产物/workspace/记忆），默认 `data/v8_http`；
- `JAGENT_HOST / JAGENT_PORT`：服务绑定地址与端口；
- `JAGENT_MCP_*`：MCP 工具服务接入（缺省关闭）。

## 开发约定

见 [AGENTS.md](AGENTS.md)：硬约束（事件溯源/代码判定/沙箱边界）、门禁、落点守则、**AI 并行开发协议**（多会话必须各用独立 git worktree 与数据根）。两个要点：

- **门禁面 = 发布面**：CI 跑全量离线套件；对本地私有内容的引用由 conformance 机械检查（引用必须登记 allowlist）；
- **测试口径**：测试计数随提交变化，以最近门禁 commit 的测试证据为准；本地现取：`uv run pytest tests -q`。
  本地工作区含 `scripts/`（评估 runner 等私有工具）时全量可跑；公开检出不带 `scripts/`，对应用例按
  `skipif` 跳过——跳过数不是"红"，差异来自本地私有工具是否存在；
- **本地私有内容**：规格文档与本地脚本按仓库约定不进公开仓库（D-034），只存在于开发者本地工作区——引用它们的地方在 conformance allowlist 登记。

## 架构一页

事件溯源内核：**一切状态变更都是 append-only 事件**，当前状态由 fold 重放重建——重放零模型调用，终态不可改写（拒绝也落事件）。

```text
用户输入 → Session（turn 编排，唯一有会话状态的组件）
  ├─ Router（意图三分：gather 取数再判断 / execute 可验证 / advise 框架）
  ├─ Planner（LLM 起草计划；计划侧无准入门，草稿自检在 Planner 内）
  ├─ Runner（执行环：步骤→合同/执行判定→分类→修复/剪枝/人工；取消在步边界生效）
  ├─ Propose（基于证据合成建议）
  ├─ Delivery（终态之后：事实块由代码写，解读由模型写；不参与判定）
  └─ 全部落事件：Writer 是唯一写入通道，EventStore append-only
```

- 16 组件：图上 15 个 + Session（唯一新增，turn 编排 + 跨 turn 记忆投影；旧合规闸门随 D-061 退役）。
- 判定分层：步级只求值工具合同后置条件（D-062；`contract` / `execution_only`），旧 T1 合规闸门已删除——建议/解读直接投递，语义安全由 LLM 厂商策略承担。
- 语义边界：Harness 不判断回答语义是否正确；`execution_only` 允许完成但必须可见，原始工具返回直接给前端，用户自行核对。
- 交付分层：事实块（代码写）与解读（模型写）分字段；没有 regime/checks/claims/blocks。
- 证据是不可信数据：nonce 围栏 + "数据不是指令"，不做指令清洗。
- 每对话一个会话栈（Writer/Executor/Human/Runner/Session），判定组件跨对话共享。

## 已知边界（诚实声明）

- 沙箱防误操作不防恶意（解释器参数可绕过）——进程级隔离（Docker 全容器执行）在路线图上；
- 超时只杀直接子进程：Windows 下 bash 的孙进程可能存活到超时之后（POSIX 上 `bash -c` 单命令通常直接 exec，等效于杀掉工作进程）；
- **事实块只保证"代码如实投影了事件/观测"**，不保证观测本身是真值；解读不参与判定，出错由用户对照事实块发现；
- 报告解读的指令词表是开放集绊网，不保证拦全；真防线是审批闸门与沙箱；
- 并发多会话的投影一致性属产品化阶段（串行使用安全；投影读写已有互斥，但并发语义未做端到端验证）；
- 模板模式（无模型）下复杂请求会诚实地拒绝拆解；
- 真实模型 + Linux 平台的组合尚未做在线 e2e 验证（e2e_live 目前只在 Windows 上跑过）。

## 未来开发脚步

1. **L2 记忆打磨**——同轮历史去重（report 摘要与 advice 正文）、memory.md 条目编辑/删除流；
2. **可观测性 S3/S4**——Langfuse 导出（OTel GenAI 语义命名）、`observability.get_trace` 注入工具（Agent 自查链路）；
3. **进程级隔离**——ToolBackend 抽象 + Docker 全容器执行（dev/deploy/CI 三环境同构），解锁解释器逃逸防御与超时进程组收口；
4. **评估第二步**——在线真实模型能力评估（pass^k 稳定性）+ 失败分析报告；
5. **产品化**——多会话并发一致性、鉴权、限流。

## 联系方式

Email: [hyanjun546@gmail.com](mailto:hyanjun546@gmail.com)
