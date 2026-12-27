# 未完成清单（唯一待办）

> 本文件是**唯一的待办来源**。之前分散在 `feature-inventory` / `small-wins` / `ui-copy-proposal` 三份的内容已合到这里，那三份已删除。
> 口径：按**代码**判断，路由在 ≠ 功能通。
> 完成定义：代码 + 测试 + 文档一行 + 提交，缺一不算完成。

---

## 一、后端半成品（接口在、功能没闭环）

| # | 项 | 现状证据 | 该做什么 | 量 |
|---|---|---|---|---|
| **H1** | 记忆只读不写 ✅ 已修（B7） | `session_put`/`shared_put` 定义后**零调用**；`_memory_digest` 永远读空表 | `_summarize_phase` 末尾写 `last_conclusion` | ~15 行 |
| **H2** | 预算不生效 ✅ 已修（B10） | `BUDGET_CONSUMED` 从不 emit；`budget.exhausted` 全仓 0 处；`max_wall_s` 只校验类型 | 每步 emit + 超限 `failed{budget_exhausted}` | ~20 行 |
| **H3** | 规则快路径 ✅ 已接（默认不启用） | `config/rules.toml` + `Config.pes_rules` 已接；坏配置启动即 `ConfigError` | 完成 | ~30 行 + 1 TOML |
| **H4** | 审批指纹不对账 ✅ 已修（B12） | `payload_hash` 已记录、`fold` 存了 `approved_hash`，`decide` **从不比对** | 恢复前比对，不一致拒恢复 | ~10 行 |
| **H5** | 范式分派 ✅ `flow` / `agent` / `bounded` 全打通 | `flow`、`agent`（`code_runner`）、`bounded`（`explore`）均可执行；未知范式计划期直接拒 | 完成 | 中 |

## 二、实现了但没验收

| # | 项 | 现状 | 动作 |
|---|---|---|---|
| V1 | `replan` 路径 ✅ 已覆盖（hermetic） | B11 用例（确定性失败 → replan → v2 再执行）已跑出 `plan.revised` + 两次 `commitment.decided` | 真实链路仍待验收 |
| V2 | `cancel` ✅ 已覆盖（管线级） | `test_cancel_during_planning_settles_cleanly`、`test_cancel_is_idempotent` | HTTP 面与真实链路各补一次 |
| V3 | ✅ 白名单收窄为 `content_status` | 白名单支持，pipeline 只发 `content_status` | 完成 |
| V4 | 技能 | ✅ 已完成：`SKILL.md` 解析/导入、静态安全扫描、`/skill-name` 激活与 `scripts/` 沙箱只读投放 | Plan B+ 技能包机制落地 |
| V5 | ✅ 已加 `GET /requests/{id}/artifacts/{aid}` | `ArtifactStore.get_bytes` 只有内部调用 | 完成（含归属/mime/大小/完整性校验） |
| V6 | 前端 4 个死声明 ✅ 已删 | `/api/runs/{id}/events`、`/timeline`、`/api/flow/topology`、`/api/metrics/session` 后端没有、前端也没调用过 | 已从 client 删除（连带 7 个孤儿类型） |

## 三、前端待接线 / 文案遗留

| # | 项 | 现状 | 动作 |
|---|---|---|---|
| F1 | 原始事件查看器 ✅ | 后端 `/requests/{id}/events` 带 `at`/`step_id`；前端「事件」页签逐条展开 payload | 完成（纯前端 + 端点补两个字段） |
| F2 | planner 视图 ✅ | 能力清单页内「模型看到什么」视图：四个字段 + schema 折叠 + 字符数 | 完成（页内视图，未新增路由） |
| F3 | 被拒原因展开 ✅ | 控制面「被拒 N 次」可展开；`code` / `kind` 两种 issue 形状都认 | 完成（纯前端） |
| F4 | 写回内容 ✅ | 控制面摘要旁「查看正文」，按需读 `/requests/{id}/writeback` | 完成（client 新增 `requestText`） |
| F5 | 记忆查看 ✅ | 任务详情「记忆」对话框；读 `/sessions/{id}/memory` | 完成（H1 已写入，页面不再恒空） |
| F6 | 环境表单残留 ✅ | `FormState` / 请求体 / `EnvironmentUpsert` 已无 Headers 与 TLS；后端 `EnvironmentIn` / `rows()` 同步删除 | 完成（旧请求的多余字段静默忽略） |
| F7 | 技能页 | ✅ 已完成：支持 `SKILL.md` 三合一导入、风险提示徽章、源码审计抽屉与工作台跳转 | 随 V4 |

## 四、可选小扩展（地基已有、只差接线）

| # | 项 | 已有部分 | 打通什么 | 量 |
|---|---|---|---|---|
| **S1** | 外置能力包示例 ✅ 已完成（2026-12-25） | `DirectoryProvider` 已实现；示例模板见 `examples/providers/sample-api-health/capabilities.toml` | 复制到 `data/pes/providers/` 即用 | **0 行**（1 个 TOML） |
| **S2** | token 真实化 ✅ 已修（B8） | — | 成本可见；模型对比 | 完成 |
| **S3** | 每步耗时进事件 ✅ 已修（B9） | — | 慢步定位 | 完成 |
| S5 | ✅ 预算/成本展示（2026-12-13） | `compat.console_view` 已补 `cost`（budget / tokens_in / tokens_out / calls）；运行详情显示 Token 与预算 | 完成 | 纯前端 + compat |
| **S6** | ✅ Planning 结构化输出约束（`submit_plan` / `ask_clarify`） | 已完成：外层 `llm_plan` 在 `ToolCallingModelPort` 下默认通过 `PLANNING_TOOLS` + `tool_choice="required"` 提交计划/澄清，并支持 400 自动剥离降级、纯文本 JSON 兜底及 `JAGENT_PLANNING_STRUCTURED=0` 逃生开关（`test_structured_planning.py`） | 完成 | 小 |

**建议先做 S3 → S2 → S1**（合计 ~28 行 + 1 文件），一次提交补齐控制面与成本可见。

## 五、历史包袱清理（与功能无关，另开一刀）

| 级别 | 内容 | 量 |
|---|---|---|
| A | ✅ 2026-12-13 已清理：实际核查后删 **14 个**零引用类/枚举（`ApprovalResolution`/`IntentType`/`IntentDecision`/`Question`/`Citation`/`Advice`/`EvidenceItem`/`EvidenceBundle`/`ClarifyDraft`/`ReplyDraft`/`AdviceDraft`/`MemoryEntry`/`MemoryDraft`/`Delivery`）+ `PlannerDraft` 别名。原清单里的 `OnFail`/`EvidenceReq`/`RunVerdict`/`StepReport` 仍被活代码引用（Step / Plan / Result），**未删**；`Slot` 在 A 级时仍被 fold 使用，随后由 B 级同批删除 | -163 行（整次 A 级净删 169 行） |
| A | ✅ 2026-12-13 已清理：`compat.empty_domain()` 只剩 skills 用 → 端点内联 `{"skills": []}`，函数删除 | -12 行 |
| B | ✅ 2026-12-13 已清理：实际核查为 **14 个无生产者事件**（`turn.received` / `intent.routed` / `intent.confirmed` / `slot.updated` / `turn.ended` / `plan.amended` / `step.state_changed` / `step.fingerprinted` / `step.invalidated` / `env.fingerprinted` / `report.rendered` / `advice.delivered` / `memory.proposed` / `memory.resolved`）；同批删 fold 14 个 handler + dispatch、`writer._expand_amended/_amended_state_draft/step_to`、`statemachine` 的 stale 支路，以及只被这些 handler 写的会话/步骤字段（`Slot` / `dynamic_slots` / `history` / `pending_memory` / `last_intent` / `last_outcome` / `invalidated_by` / `end_fp`）。`step.state_changed` 的唯一生产者就是同样删掉的 `writer.step_to` | -381 行 |

> B 级删掉了事件类型本身；`EventStore.read` 先按原始 type 字符串校验哈希链，再跳过已删
> 类型（旧账本仍可读，但这些事件不再进投影）；`SCHEMA_VERSION` 升到 4。本机
> `data/pes/events.db`（352 条）已核查不含这些类型。

## 六、建议顺序

```text
第 1–4 批（S3/S2/S1 → H4/H2 → H1/F5 → H3）与前端 F1–F6、V6：2026-12-12 全部完成。
剩余按这个顺序：
  R2 retry_hint 注入面 → R3 自引用/下游引用 → R4 校验器与绑定器收敛
  → R5/R6/R7/R8/R9（小不一致与测试缺口）
  → §五 A 级（✅ 2026-12-13，净删 169 行）→ §五 B 级（✅ 2026-12-13，净删 381 行）
  → S5 成本展示（✅ 2026-12-13）
  → F7/V4 技能、H5 bounded 细化（要先定概念）
```

## 七、不要做

- 为了"看起来完整"加 A/B、多租户、知识库 Kernel（用户不多，全是抽象）；
- 先做 UI 再做能力（测试平台就是这么活了 1 天、删了 10,613 行）；
- 把 `compat.py` 当内核改（它只是前端契约）。

## 八、Bug 清单（全部已修，附验收证据）

> 2026-12-12 一次性修复，**先红测试后修复**：`tests/v9/test_bug_fixes.py` 12 个用例
> （修复前 10 红，修复后全绿）。真跑后端的验收结果见每行"证据"。

| ID | 严重度 | 现象 | 修复 | 证据 |
|---|---|---|---|---|
| B1 | P0 | 环境启停后 MCP 全报 `Missing X-api-key` | `environments.servers()` 统一回落 `.env` 共享 key，`build_pes` 复用同一条路 | 29 个能力；切换环境后 MCP 调用正常 |
| B2 | P0 | 取消不协作，事件流被写脏 | 新增非终态 `cancel.requested`；`_running` 登记在跑请求；阶段边界检查；无执行体时由取消方直接收口 | 规划中取消 → `cancel.requested → model.called → stage.finished → run.cancelled`，非法转移 0，冻结计划 0，投影 `cancelled` |
| B3 | P1 | 终态被后续事件覆盖成 running | `projection.project` 加终态粘滞守卫 | 取消运行投影 `cancelled`，`plan_version=0` |
| B4 | P2 | API 未命中回落 SPA（200 HTML） | 保留前缀（api/requests/capabilities/healthz/sessions）未命中 404 | `/api/nope` 404、`/tasks/create` 仍 200 |
| B5 | P0 | 跨步绑定整链失败（`data.item` vs `data.items`） | `harness/binding.py`：严格 → 容错（大小写/单复数/列表内搜索/唯一命中）→ 可诊断；观测结构样本注入 Planning（现为 `observed_schemas.py`） | 真实链路 2/2 通过，绑定失败 0 次 |
| B6 | P1 | REPAIR 不可达（damage 含自身） | `commitment.py`：损伤只算下游；REPAIR 仅属 assertion 且有上限，用尽退化 REPLAN | 单步失败 `damage=0.0`（原 1.0）；单测覆盖 REPAIR 可达 |
| B7 | P1 | 记忆恒空 | 收口后写 `last_conclusion`/`last_request` | `/sessions/s_live1/memory` 有真实结论 |
| B8 | P2 | token 恒 0 | `llm_plan`/`llm_summary` 回传 `reply`，`_model_called` 取真实 usage | planning 24516/566、summarizing 2150/1316 |
| B9 | P2 | 步骤耗时没进事件 | `step.finished` 带 `duration_ms`；投影与运行台展示 | 事件 `[3763, 3260]`；运行台同值 |
| B10 | P1 | 预算从不生效 | 每步 emit `budget.consumed`；执行循环检查 `max_wall_s` | `[('step',1),('step',2)]` |
| B11 | P2 | 裁决不带计划版本 | `commitment.decided` 必填 `plan_version` | 裁决 `plan_version=1`，控制面显示 `v1 · t1：重写计划` |
| B12 | P0 | 审批指纹不对账（批准 A 执行 B） | `decide` 前比对 `digest_of(step.args)` 与 `approval.payload_hash`，不一致 → `approval_payload_mismatch` | 单测（同参数放行/篡改拒绝）；正常审批回归通过 |

| B13 | P0 | 引用不支持负下标：`item[-1].date_ms` 被当成字段名 | `binding.split_reference`/`_from_sequence` 支持 `[-1]` 与 `.-1`；恢复"唯一列表容器下钻"（`data.0` → `data.item[0]`） | 单测 3 条；真实链路 588170 从"绑定失败"变为"到达工具" |
| B14 | P1 | 绑定值类型不对：`stdout` 带换行的字符串塞进 integer 参数 | 新增 `coerce_to_schema`：按工具声明的 JSON 类型对齐（integer/number/boolean/string），失败报"需要 X，得到 Y" | 单测 2 条 |
| B15 | P2 | 结构样本只展示首个元素，看不出"某些元素缺字段" | `describe_shape` 对列表取**首尾并集**，缺失键标 `?`（如 `date_ms: "int?"`） | 单测 2 条 |
| B16 | P2 | 类型对但单位不对：`20251219` 当毫秒时间戳 | `_guard_unit`：按字段说明里的"毫秒"做下限校验，当场指出"看起来是 YYYYMMDD" | 单测 1 条 |

### 仍待做（不是 Bug，是功能）

**W1 / W2 是本次真实链路暴露的根因，也是业内标准解。范围刻意压到最小：只做这两件，不做代码执行、不改引用 DSL、不做高层能力包。**

| # | 项 | 现状 | 要做到什么 / 动作 |
|---|---|---|---|
| **W1** | **输出 schema** ✅ 已完成 | 已实现两条路：① 厂商声明的 `observations_schema` **直接进能力描述**（`providers._output_schema`）；② 没声明的由 `harness/observed_schemas.py` 从真实调用学习、持久化，并作为提示词的结构小节。数组取首/中/尾并集，缺任一元素的键不进 `required`；原 `samples.py` 已合并进来。 |
| **W2** | **引用结构校验（R4 收敛）** ✅ | 计划期与执行期共用 `reference_path.walk`；schema 按**合同**解释（X1：非空 properties 即全集） | 结构层（sound）：路径/索引/容器/封闭对象缺失键；预测层（Y1）：只拒容器 ↔ 标量错配，`string→integer` 放行；单位交给派发时 `_guard_unit` |
| H3 | ✅ 规则快路径 | `config/rules.toml` + `Config.pes_rules` 已接；坏配置启动即 `ConfigError` | 完成（默认不启用） |
| H5 | ✅ `flow`/`agent`/`bounded` 已接，未知范式拒 | `flow`、`agent`（`code_runner`）、`bounded`（`explore`）均可执行 | 完成 |
| V3 | ✅ 白名单收窄 | 只允许 `content_status`；`kv/*` 仅旧库行兼容 | 完成 |
| V5 | ✅ 产物读取端点 | `GET /requests/{id}/artifacts/{aid}` 已加（归属/mime/大小/完整性校验） | 完成 |
| V6 | ✅ 前端 4 个死声明 | 后端没有、前端也没调用 | 已从 client 删除 |
| F1–F6 | 前端接线 ✅ 2026-12-12 | 事件 / 模型视角 / 被拒原因 / 写回正文 / 记忆 / 环境表单 | 已接（F7 技能页随 V4） |
| S1 | ✅ 示例在 `examples/providers/demo/` | `DirectoryProvider` 已实现，`data/pes/providers/` 是空的 | 加 1 个示例 TOML（0 行代码） |
| S5 | ✅ 成本展示 | token 已真实（B8），compat 已补 `cost`，运行详情显示 | 完成 |

### 约定（本轮确立）

- **取消是请求不是状态**：`cancel.requested`（非终态）→ 执行体在阶段边界收口 → `run.cancelled`。没有执行体时取消方直接收口。
- **损伤只算下游**：失败步自身不算损伤；否则短计划的 REPAIR 永远不可达。
- **REPAIR 只属 assertion**：deterministic 重跑必然同样失败，交回 Planning。
- **绑定三段式**：严格 → 容错（唯一命中）→ 可诊断（列出可用键）。
- **记忆是派生缓存**：事件流仍是唯一真相；记忆只做 Planning 的提示。
- **类型对 ≠ 语义对**：`20251219` 是 integer，但不是毫秒时间戳；单位由字段说明守卫。
- **学到的结构只做提示**：`observed_schemas` 不自动加后置条件——一次观测不是合同。

## 九、从未开始（明确没做，不是"半成品"）

> 这些不是欠债，是**没打算做**；列出来是为了避免"以为有"。

| # | 能力 | 现状 |
|---|---|---|
| N-1 | 多租户 / 账号 / 权限 | 只有 `tenant_id` 字段随事件落账，无隔离、无鉴权 |
| N-2 | 长期记忆 / 知识库 Kernel | ✅ 部分完成（2026-12-26，`fc6ebbe`）：跨会话 `UserMemoryStore` + `user_id` 隔离 + 审批与前端「记忆」页已落地；向量库检索按需延后 |
| N-3 | 技能包机制 | ✅ 已完成：目录包持久化（`skills/<id>/SKILL.md` + `scripts/`）、版本标识、风险扫描与只读投放 |
| N-4 | 子 Agent（`coderunner` / `B'`） | ✅ 已完成：`CodeRunner`（形态 1）已合入 `main` 并升级为原生 OpenAI Function Calling（`515615c`）；形态 2 存档于 `feat/coding-subagent` |
| N-5 | 流式输出 | ✅ 已完成（`2cc9ed4`）：`POST /chat/stream` 与 `GET /jobs/{id}/stream` SSE 实时流式推送已上线 |
| N-6 | 并发与限流 | 同步执行、无队列、无限流；同会话并发未定义 |
| N-7 | 部署与运维 | ✅ 部分完成（`bde6679` / `aa52967`）：`Dockerfile` / `docker-compose.yml` / 本地启动脚本与 GitHub Actions CI 已全绿；指标导出、告警与自动备份未做 |
| N-8 | 评测与回归集 | ✅ 已完成（`31b3b7c` / `90918ce` / `222462c`）：453 条 pytest + `evals/` 结构化基准集 + 历史快照 + A/B Diff + 观测中心一键转评测 |
| N-9 | 产物与事件库治理 | 无 GC、无压缩、无导出/迁移 |
| N-10 | 模型路由 / 兜底 | `ab_bucket` 落了账但**没有路由**；无备用模型、无降级链 |
| N-11 | 审批过期处理 | ✅ 已完成（2026-12-26，`e23b292`）：默认 30s 超时自动取消定时器 + 启动/查询惰性清理历史僵尸单 + 前端实时倒计时（`test_approval_timeout.py`） |
| N-12 | 取消后恢复 | `cancelled` 是终态；取消后不能续跑，只能重发 |

## 十、分片进度（一个一个做）

| 片 | 内容 | 状态 |
|---|---|---|
| **W1** | 输出结构学习（声明进能力块 / 学到进提示词） | ✅ 2026-12-12 |
| **W2** | 引用校验（结构 sound + 预测层） | ✅ 2026-12-13（R4 收敛到 `reference_path.py`） |
| H3 | 规则快路径接线（`config/rules.toml`，默认关闭） | ✅ 2026-12-12 |
| S1 | 外置能力包示例 `examples/providers/demo/` | ✅ 2026-12-12 |
| V5 | 产物读取端点 | ✅ 2026-12-12 |
| V3 | 写回白名单收窄 | ✅ 2026-12-12 |
| S4 | 删除假旋钮 `Capability.timeout_s` | ✅ 2026-12-12 |
| F1–F6 | 前端接线（6 条） | ✅ 2026-12-12 |
| F7 | 技能页 | ✅ 2026-12-26（随 V4，支持 `SKILL.md` 导入与源码审计） |
| V6 | client 死声明清理 | ✅ 2026-12-12（4 个端点 + 7 个孤儿类型） |
| R2 | 重试 / 重规划提示围栏化（不可信数据块） | ✅ 2026-12-13 |
| R3 | 自引用 / 下游引用计划期拒绝 | ✅ 2026-12-13 |
| R4 | 引用引擎收敛（唯一语法 + STRICT/MONOTONE） | ✅ 2026-12-13 |
| R5 | `reload()` 尊重 `with_mcp=False` | ✅ 2026-12-13 |
| R6 | 删除 `apply_to` / `last_updated` 死代码 | ✅ 2026-12-13 |
| R7 | 测试缺口补回归（非引用花括号/空计划/重规划原因/写盘失败/能力块/出参形状） | ✅ 2026-12-13 |
| R8 | 五处小不一致（replan 版本 / issue 形状 / rules / 产物端点 / 注释） | ✅ 2026-12-13 |
| R9 | `_planning_phase` 拆分（90→58 行） | ✅ 2026-12-13 |
| §五 A 级 | 删除零引用类型 + 内联 `empty_domain`（净删 169 行） | ✅ 2026-12-13 |
| §五 B 级 | 删 14 个无生产者事件 + fold/writer/statemachine 同批（净删 381 行） | ✅ 2026-12-13 |
| H5 | `bounded` 范式 | ✅ 计划期拒绝（不静默当 flow） |
| S5 | 成本展示（compat 补 budget/tokens + 运行详情） | ✅ 2026-12-13 |
| **C 级清理** | 删死代码与 `harness/fold.py` 双套投影（`Writer` 收敛为轻量状态守卫）+ 清理过时文档与配置 | ✅ 2026-12-14 |
| **Coding B'（形态 2 存档）** | `feat/coding-subagent` 分支保留 W0a / W0b / W1a（修改现有仓库的 SWE-agent 底座） | ⏸️ 存档于 `feat/coding-subagent` |
| **CodeRunner W1（形态 1）** | `subagents/coderunner/{contracts,env}.py`（契约与跨平台临时沙箱 `LocalEphemeralEnv`） | ✅ 2026-12-14（`feat/code-runner`） |
| **CodeRunner W2（形态 1）** | `subagents/coderunner/runtime.py`（有界写-跑-修执行循环 + `ArtifactStore` 落盘 + `parse_json_object` 下沉） | ✅ 2026-12-14（`feat/code-runner`） |
| **CodeRunner W3（形态 1）** | `SubAgentProvider` + `planning.py` / `execute.py` 接入 PES 主链路 | ✅ 已完成（已合入 `main`，见 §十七） |
| V4/F7 | 技能页（`SKILL.md` 技能包导入、安全审计与沙箱只读投放） | ✅ 已完成 |
| V1/V2 | 真实链路 / HTTP 取消验收 | ⏳ 等模型额度 |

每片的完成定义不变：**代码 + 测试 + 文档一行 + 提交**；真实链路验收等模型额度恢复后统一补。

前端这片的验收口径（2026-12-12 实跑）：`npm run build`（含 `tsc -b`）通过；`eslint` 0 error；
`vitest` 新增 11 条（`pes-format` 9 + `ControlPlane` 2）通过；起服务后 `/requests/{id}/events`
带 `at`/`step_id`、`/capabilities?view=planner` 只回四个字段、`/requests/{id}/writeback` 回 JSON 正文、
`/sessions/{id}/memory` 有 `last_conclusion`、未知请求统一 404。

顺手修掉的三处前端旧账：证据页不再渲染空的「工具参数/检查」盒子（后端本来就没给）；
日志页 ref 不在渲染期写；能力清单三个 queryKey 补全 `envId`。

## 十一、审查遗留（第二轮，未做）

> 2026-12-12 第二轮子代理审查（提交 `879fd75` 后）列出、**我尚未处理**的项。已修的四条见 `da1342a`：
> `referenced_keys` 递归（原死代码）、执行器对缺步 fail-closed、能力块按字符解包、learned 退出计划期硬判定。

| ID | 严重度 | 问题 | 证据 / 位置 | 动作 |
|---|---|---|---|---|
| **R1** | **P1** ✅ 已解决（2026-12-12） | 提示词预算：能力块 clip 24k、单条 MCP outputSchema 上限 2 万 → 深结构会被截断 | `planning.py:_CAPABILITY_BUDGET_CHARS = 400_000`（≈100k tokens）；`adapters/mcp.py:_MAX_OUTPUT_SCHEMA_CHARS = 200_000`；回归 `test_capability_block_keeps_large_output_schema`（60k schema 不被截） | 纯预算调大，不做 shrink；`capability_snapshot` 仍带全量（按 1M 上下文取舍） |
| **R2** | P1 ✅ 已解决（2026-12-13，第四轮补全） | 提示词注入面：retry / replan / 学到的返回结构 / 会话记忆全是裸拼，换行与 Unicode 行分隔符可伪造指令段 | `planning._single_line`（控制字符、U+200B–200F/202A–202E/2060–2069、U+2028/2029 → 空格）+ `_hint_block`/`_fenced_text`；`retry_hint_block`、`replan_hint_block`、`output_schemas`、`memory_digest`、能力块全部走 `untrusted_block`（声明 + 确定性 nonce + `| ` 前缀）；`llm_plan` 只收结构化 `retry_issues`/`replan_context` | 回归 `tests/v9/test_retry_hint.py` 18 条 |
| **R3** | P1 ✅ 已解决（2026-12-13，第四轮补强） | 自引用 / 下游引用能过计划期，执行期才报 `unknown step` 或成环 | `reference_check._check_one`：先拒 `head == step.id`，再用 `_ancestors` 依赖闭包拒"引用下游"；后定义但无环的引用仍放行（freeze 补依赖重排）；大小写写错时提示真实 id（含"指向当前步"的变体） | 回归 `tests/v9/test_reference_check.py` 本文件 20 条（R3 累计新增 9 条） |
| **R4** | P1 ✅ 已解决（2026-12-13） | 校验器与绑定器两套：数组名字误拒、并集容器不下钻、语法三份、歧义文案不一 | 新增 `pes/reference_path.py`：唯一语法（含 span）+ `ValueNode/SchemaNode` + `walk(STRICT/MONOTONE)`；binding / reference_check / executor 全部接入；X1 合同语义、Y1 预测层；矩阵测试验单调性 | 回归 `tests/v9/test_reference_matrix.py` 22 条 + 既有用例 |
| **R5** | P2 ✅ 已解决（2026-12-13） | `reload()` 忽略 `with_mcp=False`，永远 `discover_mcp_tools` → hermetic 实例会打真实 MCP | `PesApp.with_mcp` 落装配信息；`reload()` 对 `with_mcp=False` 跳过 discover 与 MCP Provider 构建；回归 `test_reload_respects_with_mcp_false`（monkeypatch discover 为抛错） | 只改 reload；阶段二/三无影响 |
| **R6** | P2 ✅ 已解决（2026-12-13） | 死代码：`ObservedSchemaStore.apply_to`（无生产调用，仍有测试在测）、`last_updated`（返回假时间戳）。（`_ancestors` 已由 R3 启用） | 两方法与只服务于它们的 imports/测试一起删除；`describe/record/get` 不变 | 无行为变化 |
| **R7** | P2 ✅ 已解决（2026-12-13） | 测试缺口：`{{title}}`/`{{ 1 + 2 }}` 不校验、空计划/无结构放行、`retry_hint`/`replan_reason`、`_save` mkdir 失败、能力块可读性、`_output_schema` 名称不一致/`required` 丢失 | 逐条补回归：非引用花括号不校验不补依赖；空计划/无 schema 放行；replan 被拒时 `plan_version` + `run.failed.replan_reason`；`_save` 写失败不打断 record；能力块含标题/声明/行前缀；`_output_schema` 只暴露观测名且不复制 `required` | 全部为测试，无行为变化 |
| **R8** | P2 ✅ 已解决（2026-12-13） | 五处小不一致：`_replan` 的 `attempt` 实为 plan version；`fold._plan_rejected` 有 `code`/`kind` 两套；`rules.toml` 坏规则请求期 500；产物端点不校验归属/mime/大小；`_TYPE_COMPATIBLE` 注释重复 | replan 改用 `plan_version`（contracts 允许 attempt/plan_version 二选一 + 正整数校验，投影与 UI 显示 vN 修订）；issues 统一 `{code, detail}`（引用类 `code="reference"`，fold 仍容忍旧 kind 形状）；rules.toml fail-closed（when 语法/args 表/未知字段/falsey 非数组，when 冒号后空白归一）；产物端点校验归属 + 落账 mime（白名单形状，防响应头注入）+ 先 stat 再读的 5MB 内联上限（413），完整性失败 409；`_TYPE_COMPATIBLE` 已随 R4 删除 | 回归：rules 坏配置/空白归一、产物越权/超大/完整性/污染 mime、投影 plan_version、旧 attempt 回放 |
| **R9** | P2 ✅ 已解决（2026-12-13） | `_planning_phase` 92 行（craftsmanship WARN），可抽 `_validate_and_freeze()` | 抽 `_rule_draft` / `_accept_draft` / `_fallback_draft`；主函数 90→58 行，事件顺序不变 | 全量测试回归 |
| **R10** | P2 | 规则计划（`rule_plan` / 降级兜底）绕过 `check_references`：自引用/下游引用对静态规则不判 | `pipeline._planning_phase` 规则分支直接 `freeze` | 记录不改：规则由作者保证；环/不可解走 `plan_not_executable`，自引用等运行期错误走该步 `invalid_args` |

### 需真实链路验收（模型额度恢复后）

- 厂商 `outputSchema` 描述的是 payload 还是 result 包装（决定 `_walk` 依据对不对）；
- 真实模型是否会为引用填 `depends_on`（R3 之外还有没有别的形状）；
- 审批恢复跨 `reload()` 是否还会 `tool_contract_changed`；
- 588170/600519 这类真实调用下，W1/W2 的误拒率；
- 不同模型的计划形状差异 vs 计划期误拒率（按模型统计；过严时按 §十五「模型差异与严格度」的单点放宽）。

## 十二、第三轮审查（前端接线，2026-12-12）

> 子代理审查 `1418d76` / `02dc838` 后的处置。**已修的在这里，不修的写明理由**，避免下一轮重复讨论。

| 级别 | 发现 | 处置 |
|---|---|---|
| **P0** | Vite dev 代理只包 `/api`、`/chat`、`/runs`、`/healthz` → F1/F2/F4/F5 在 `npm run dev` 下命中 SPA 回退（200 HTML），前端解析报错 | ✅ `vite.config.ts` 补 `/requests`、`/sessions`、`/capabilities`；README 代理清单同步 |
| P1 | 事件页每 2s 全量重下，且对每条 payload 无条件 `JSON.stringify`；`plan.frozen` 可带 200k 的 `capability_snapshot` | ✅ 改成只读快照 + 「刷新事件」按钮；payload 只在展开时序列化 |
| P1 | `requestWriteback` 的 `JSON.parse` 失败无兜底（200 HTML/空 body 抛 `SyntaxError`） | ✅ `parseWritebackBody`：空 body→`{}`，非 JSON→可读 `ApiError`（用例覆盖） |
| P1 | F2 的"字符数"不是提示词能力块真实长度；schema 折叠时也 `JSON.stringify` | ✅ 文案改为"能力矩阵 JSON，不含围栏与截断"；schema 展开才序列化 |
| P2 | `issues` 非数组时 `.length`/`.map` 会崩 | ✅ `issueList()` 兜底 + `ControlPlane` 组件测试 |
| P2 | 记忆查询页面挂载即发；别的入口收口后缓存不刷新 | ✅ 打开对话框才读（`enabled: memoryOpen`），每次打开按 stale 重取 |
| P2 | 日志页 SSE 忽略 `VITE_API_BASE`；历史轮询覆盖已到的 SSE 行 | ✅ `api.logStreamUrl()`；按 id 合并 |
| P2 | 事件轮询依赖 console 终态，console 报错会无限每 2s 重试 | ✅ 改为手动刷新后自然消失 |
| P2 | 后端 `EnvironmentIn`/`rows()` 仍留着不生效的 `headers`/`tls_allow_self_signed` | ✅ 两端删除；旧请求多余字段被 Pydantic 静默忽略（用例锁定） |
| P2 | `/requests/{id}/writeback` 未知请求返回 `{}` 200，与 events 的 404 不一致 | ✅ 改 404（用例覆盖） |
| P2 | 文档口径：F1–F7 ✅、61 条 pytest、16/14 个死代码 | ✅ 改为 F1–F6、68 条、18/12 |
| P2 | 前端无测试 | ✅ 新增 11 条（`pes-format` 9 + `ControlPlane` 2）；`optimizeDeps` 预打包避免冷缓存首次运行的 "Invalid hook call" 假失败 |
| P2 | `ControlPlane` 内嵌 `useQuery`，不再是纯展示组件 | **接受**：查询只在展开写回正文时启用；上移要加四个 props，不值 |
| P2 | `RequestEvent.at`（秒）与 `RunRow.at`（ISO）同名不同义 | **接受**：两处类型注释已写明语义；改名要动后端契约 |
| P2 | `ui-admin/dist` 不入库 | **接受**：构建产物；部署前 `npm run build`，本轮验收已用新 dist |

> 2026-12-13：这 3 个文件已按中文化后的标签修正断言；当前 `npm test` 为
> 11 files / 84 tests 全绿（`sidebar-data`、`search-provider`、`config-drawer`）。

## 十三、第四轮审查（R2/R3 后续，2026-12-13）

> 子代理审查 `ce98193` 后的处置。P1 已修，P2 分诊结果如下（不修的写明理由）。

| 级别 | 发现 | 处置 |
|---|---|---|
| **P1** | `output_schemas` / `memory_digest` 仍未围栏：工具名、字段名、上一轮结论可带换行，能伪造系统行 | ✅ 两者走 `_fenced_text` → `untrusted_block`；能力块也统一到同一围栏（标题 + 声明 + `| ` 前缀） |
| P2 | `retry_hint_block` 先切片再过滤，前 5 条为空会丢掉后面的有效 issue | ✅ 先过滤再计数 |
| P2 | replan 旧计划只回灌 8 行，`max_steps=10` 时尾步被静默丢掉 | ✅ 上限 12 行；截断时标注"仅列前 N 步，共 M 步" |
| P2 | `_ancestors` 注释与"环上会含自身"的实际语义不符 | ✅ 注释写明；补闭包语义用例 |
| P2 | `{{T1.x}}` 只报"不存在"，不提示大小写写错 | ✅ 检测到大小写近似时提示真实 step id |
| P2 | `_single_line` 不处理零宽 / 双向控制字符 | ✅ U+200B–200F、U+202A–202E、U+2066–2069 与行分隔符一并压掉 |
| P2 | 能力块只有标题、没有数据声明与规则 | ✅ 统一走 `_hint_block`（能力块、retry、replan、observed、memory 同一口径） |
| P2 | 提示词渲染仍分三层（`describe()`/`_memory_digest()` 各自拼文本） | 部分：围栏已集中在 planning；生产者仍返回文本，暂不改签名（与 R8 的"契约收敛"一起做） |
| P2 | 重试 detail 截断在字段列表中间 | **接受**：`clip` 已带"…（已截断）"标注；提高上限会挤掉别的上下文 |
| P2 | 测试缺口（确定性、U+2028、非 dict issue、互引用环、后定义步经 freeze） | ✅ 补 14 条（R2 +9 / R3 +5）；两个文件共 38 条 |
| P2 | 规则计划（`rule_plan`/降级兜底）绕过 `check_references` | 记录为 **R10**，本轮不改（规则由作者保证） |

## 十四、第五轮审查（R2/R3 收尾，2026-12-13）

> 复审确认 P1 已闭环；以下是它最后一批 P2 的处置。

| 级别 | 发现 | 处置 |
|---|---|---|
| P2 | 能力块正文绕过 `_single_line`：零宽/双向控制仍留在 JSON 里 | ✅ 正文过 `_PROMPT_UNSAFE`（不折叠 JSON 空白）；标题改为 `## 可用的能力`，声明统一由 `DECLARATION` 承担 |
| P2 | `{{T1.x}}` 指向**当前步**的 case 变体，提示"是否想写 t1"等于建议自引用 | ✅ 先判"当前步的大小写变体"→ 明确报"指向自身"；相似提示排除当前步 |
| P2 | replan 截断标记用过滤后的行数，和"前 N 步"口径不符 | ✅ 用 `min(总数, 上限)`；补"前 12 条含空行"用例 |
| P2 | `_PROMPT_UNSAFE` 未含 U+2060 / U+180E / U+00AD | ✅ 纳入；注释明确"常见集合，不是完备的不可见字符表" |
| P2 | R10 写"执行器 fail-closed"过宽 | ✅ 改为：环/不可解 → `plan_not_executable`；自引用等运行期错误 → 该步 `invalid_args` |

## 十五、R4 引用引擎收敛（2026-12-13）

| 项 | 结果 |
|---|---|
| 核心 | 新增 `pes/reference_path.py`：唯一语法（`REFERENCE_PATTERN` + span）、`ValueNode`/`SchemaNode`、`walk(STRICT/MONOTONE)`、结构化 `ReferencePathError` |
| 语法单源 | executor 的 `_BINDING` 删除，改用 `find_references` 的 span 做整串/嵌入替换；binding 保留 `split_reference` 兼容别名 |
| **X1 合同语义** | 非空 `properties` 即该层全集；空/缺失 `properties` 视为不透明、放行；`additionalProperties` / `patternProperties` / `$ref` 刻意不读（口径写进模块 doc） |
| **Y1 预测层** | 只拒容器 ↔ 标量；`string → integer/number/boolean` 放行（`coerce_to_schema` 可能修好）；计划期单位检查移除，派发时 `_guard_unit` 负责 |
| 不变量 | 结构层：拒绝 ⇒ 任意合同内值 `binder+coerce` 必失败；`tests/v9/test_reference_matrix.py`（22 条）做最小可执行验证 |
| 阶段二/三 | 阶段二可解析输出不变，仅错误文案统一；阶段三零改动；事件形状不变（文案变化会改**新**事件 digest，旧回放不变） |
| 兼容 | 旧 `plan.rejected.issues` 的 `kind` 形状由 fold/UI 兼容；新事件统一 `code`；`attempt`/`plan_version` 二选一（正整数校验），digest 只在新事件变化 |

### 模型差异与严格度（将来可能要放宽）

当前默认是严格口径（X1 合同 + Y1 预测）。换用不同模型时，计划里的字段命名、层级、
`depends_on` 风格都会变，计划期误拒（`plan.rejected{code: reference}`）可能明显上升；
那时应当**按模型放宽**，而不是在遍历里继续加特例——否则又会回到"每个差异一个 if"。

预留的**单点**放宽位置（本轮不实现开关，避免假旋钮）：

| 放宽项 | 改哪里 | 效果 |
|---|---|---|
| "缺失键即拒"（对象属性 + 数组元素**对象**上的名字） | `reference_path.SchemaNode.closed()` 返回 `False` | 两处缺失键都变为不透明放行；语法/遍历/绑定都不动。**注意：这是关闭 X1 合同模式**，不变量里"合同内值"的口径随之改变，不是调阈值 |
| 容器 ↔ 标量的预测层 | 关闭 `reference_check._prediction_issues()` | 只剩结构层。这类错配在 `coerce_to_schema` 里是原样透传（不会失败），真正失败在工具契约层；所以它是预测，不是 `binder+coerce` 的定理 |
| 容忍范围（大小写/单复数/唯一数组下钻） | `reference_path._match_keys` / `_step_object` | **不建议按模型改**：运行期绑定同样依赖这套容错 |

触发条件（当前可用的统计口径）：`run.started.env` 已记录 `model` 与 `reference_policy`
（当前 `x1-closed+y1`）。按模型统计"含 reference 类 `plan.rejected` 的 run 数 / 该模型总
run 数"，以及"`plan.degraded{reason:"llm_exhausted"}` 的 run 数 / 总 run 数"；阈值 TBD。
超阈值再引入"按模型 / 按工具"的配置，并把统计写进验收记录。未从 env 配置的注入模型
会记为 `unknown`，统计时单列、不混入具体模型。

约束：

- 放宽只允许动上表前两行；遍历与绑定共用一套，任何"模型语法差异"都不该进核心；
- 放宽时**必须同步 `REFERENCE_POLICY`**（它写进 `run.started.env`）：只改实现不改常量，
  按模型统计会拿到错误口径；
- 若将来把 `closed` 改成实例状态（按模型/按工具构造 `SchemaNode(..., closed=...)`），
  必须同时传播到 `properties()`/`items()` 新建的子节点，否则"单点"会悄悄失效。

## 十六、第六轮审查（A/B 清理，2026-12-13）

> 子代理审计 `3a3506c` / `06f3a7f`：verdict **可接受**，P0/P1 无。P2 处置如下。

| 级别 | 发现 | 处置 |
|---|---|---|
| P2 | A 级文档还写 `Slot` 未删；A/B 净删行数与 commit 不符 | ✅ 已修正：`Slot` 改注"B 级同批删除"；A 净删 169、B 净删 381 |
| P2 | `PLAN_REVISED` 只进 projection，fold 无 handler：`run.plan` / `tool_snapshot` 停在旧计划，replan 增删步后的 `step.*` 会被 `_plan_step` 当"不在当前计划"忽略 | ✅ 2026-12-13：补 `_plan_revised`（复用 PLAN_FROZEN 语义 + 失效步回 pending）；回归 `test_replan_updates_fold_plan_and_step_status` |
| P2 | 旧账本含已删事件时 `EventStore.read` 在 `EventType(...)` 处失败 | ✅ 2026-12-13：read 先按原始 type 校验哈希链，再跳过已删类型；`SCHEMA_VERSION=4`；回归 `test_read_skips_removed_legacy_events` |
| P2 | 保留字段仍"只写不读"（`env_fp`/`probe_fps`/`model_calls`/`tokens_*`/`runs`/`clarify_round`）；`StepState.status` 只到 RUNNING，`PASSED/FAILED/SKIPPED` 无生产者 | ✅ 2026-12-13：删 `env_fp`/`probe_fps`/`runs`/`clarify_round`；`model_calls/tokens` 由 S5 读取；`step.verified` 现在写 PASSED/FAILED（`StepStatus` 去掉无效的 SKIPPED） |
| P2 | 残留注释/文档/UI：`writer` 示例 `step.state_changed`、`fold` 注释 `plan.amended`、技术架构文档事件清单、UI 仍渲染 `step.invalidated`（后端恒 false） | ✅ 2026-12-13：注释/技术架构/历史文档同步；`VerifyStep.invalidated`、`VerifyView.invalidations` 与 UI 渲染删除 |
| P2 | 契约测试只证明 projection 提到枚举，不证明 fold 处理或有生产者 | ✅ 2026-12-13：新增 fold handler 覆盖 + emit 点 AST 扫描；旧事件解析回归 |

## 十七、CodeRunner 临时沙箱执行子代理（Wave 1–3，2026-12-14）

| Wave | 交付内容 | 状态 |
|---|---|---|
| Wave 1 | `CodeRunner` 纯数据契约与跨平台（Windows/Linux）`LocalEphemeralEnv` | ✅ 完成 |
| Wave 2 | 有界“写-跑-修”引擎、`inputs/inputs.json` & `outputs/` 约定与 `ArtifactStore` 落盘 | ✅ 完成 |
| Wave 3 | `adapter.py` + `SubAgentProvider` 暴露 `code_runner (paradigm="agent")`，打通 `ArtifactRef`、`{{t1...}}` 跨步绑定、人工审批与 `Summarize` 收口 | ✅ 完成 |

## 十八、未来演进路线与待办清单（Roadmap ToDo）

> 按「一格一格爬、先单轮后宏观、先只读后隔离」的原则排序，每项均按 `AGENTS.md` 五步设计与四步 TDD 推进。

### 里程碑清单

- [x] **E1 · 通用只读探索器 `explore`（`paradigm="bounded"`）** ✅ 2026-12-15 完成（Wave 1 + Wave 2）
  - **目标**：解决开放调研/故障排查等“必须看上一步线索才知道下一步查什么”的动态分支问题，与 `flow` / `code_runner` 组成正交三原语。
  - **Wave 1**：`BoundedTask`/`BoundedResult` 契约 + `BoundedExplorer` 有界微循环引擎（四维硬预算熔断 + `untrusted_block` 围栏 + `journal.ndjson` 溯源）。
  - **Wave 2**：按 `namespaces` 运行期动态过滤 `readonly=True && side_effect="none"` 工具集（严禁副作用与嵌套子代理），通过 `ToolBundle` 接入 PES 并在 `planning.py` 放行 `bounded`。
  - **完成判据**：单轮可跑通 `explore(动态只读多跳) → code_runner(沙箱计算) → Summarize`，严格满足不变量 I5/I11 与 5 项门禁。

- [x] **E2 · 长任务工程加固（取消穿透 + 预算外置）** ✅ 2026-12-15 完成
  - **目标**：让长任务在运行中可控、参数可配置不改代码。
  - **交付内容**：
    1. 将请求级 `cancel_event` 穿透至 `CodeRunner` 与 `BoundedExplorer` 内部循环，用户取消时立即强杀 `LocalEphemeralEnv` 子进程树并销毁临时沙箱。
    2. 将 `TaskBudget` 与 `BoundedBudget` 外置到 `src/jagent/pes/config/` TOML 配置并纳入 `Config.hash` 指纹。
  - **完成判据**：运行中调用 `/requests/{id}/cancel` 能在秒级终止长任务并清理沙箱，配置修改经 `Config` 单测钉死。

- [x] **E3 · 自动化 Eval 基准集** ✅ 2026-12-15 完成（Wave 1 + Wave 2）
  - **目标**：告别肉眼盲测，为换模型、调提示词、接新 MCP 提供量化回归基线（也是未来自优化演进的前提）。
  - **交付内容**：沉淀 20~30 条覆盖 `flow` / `explore` / `code_runner` / MCP 的真实任务基准集与离线/在线评测脚本，统计规划通过率、任务成功率、Token 消耗与耗时。
  - **完成判据**：一条命令跑完基准集并产出可对比报告。

- [ ] **E4 · 生产部署强隔离（Tier-2 `DockerEphemeralEnv`）**
  - **目标**：支撑开源发布与 Linux 服务器多任务隔离运行。
  - **交付内容**：在既有 `ExecutionEnv` 协议下新增 `DockerEphemeralEnv`（`--network=none --rm` + CPU/内存限额 + 科学计算预装镜像）。
  - **完成判据**：不改 `CodeRunner` 与 PES 主链路代码，配置切换后即可在容器内完成写-跑-修并自动销毁容器。

- [x] **E5 · 宏观多轮长任务与大规模工具扩展（按需触发）** ✅ 2026-12-23 全部完成
  - **触发条件**：单轮已无法容纳分钟级跨阶段探索+开发任务，或接入 MCP 工具总数超过 50+ 导致 Planning 退化。
  - **交付内容**：
    1. ✅ 有界 `P→E→S` 宏观迭代环（`max_epochs` 硬上限 + `done/continue/blocked` 出口）与带溯源的 `Task Checkpoint`（防记忆投毒）。2026-12-19 一期完成，见 §二十。
    2. ✅ 后台异步任务执行 + SSE 进度推送（`JobExecutor` 有界调度 + 429 背压 + `EventStore` Condition 唤醒 + `GET /jobs/{id}/stream` 支持 `Last-Event-ID` 断点续传 + 有序停机）。
    3. ✅ 渐进式工具披露（2026-12-19 完成；见 §十九）。
  - **完成判据**：分钟级开放长任务可跨多轮断点续跑、可取消、无上下文爆炸。

- [x] **E6 · 子代理原生 Function Calling 适配与工具命名空间治理** ✅ 2026-12-27 全部完成
  - **触发条件**：E3 Eval 显示 `code_runner` / `explore` 频繁出现 JSON/代码字符串转义失败，或接入更多自定义 MCP 服务触发命名归属/64 字符上限限制。
  - **交付内容**：
    1. ✅ `CodeRunner`（`515615c`）与 `BoundedExplorer`（`bounded/runtime.py`）均已支持原生 OpenAI `tools` / `tool_calls`（保留纯文本 JSON 兜底）。
    2. ✅ `LocalToolProvider`（`providers.py`）显式本地白名单与 `capability_name_for_tool` `<= 64` 字符硬截断保护（含 SHA-256 防碰撞）已完成（`test_bounded_function_calling.py`）。

## 十九、E5 渐进式工具披露（方案 B，2026-12-19）

**状态**：✅ 完成（Wave 1–3）。触发条件 `len(catalog) > tool_disclosure_threshold`，默认 50；小目录行为零变化。

**实现**：

- `config/budget.toml` 新增 `tool_disclosure_threshold = 50`、`tool_disclosure_max = 12`、`tool_disclosure_summary_chars = 160`；`Budget.from_mapping` 严格校验（阈值 ≥0，其余 ≥1）。
- `CapabilityCatalog.index_entries()` 只投影 `name` + `when_to_use`；`planning._capability_index_block()` 逐条净化/截断并套 `capability_index` 不可信数据围栏，不含任何 schema。
- `planning.select_capabilities()` 用 `ModelPort.complete()` 做一次选择：只认目录中精确存在的名字（去重、保序、截断）；`None`=模型/契约失败，`()`=合法空选择。
- `PesPipeline._disclose()`：可见集 = 核心（`local`/`subagent`/`bounded`）∪ 选择结果 ∪ 种子。首次 Planning、被拒重试、重规划统一走它；`check_draft`/`freeze`/引用校验仍用完整目录，故“未披露但目录中合法”的能力仍可执行——披露不是权限边界。
- 失败路径：首次选择失败按既有 `max_plan_attempts` 重试，耗尽走 rule 降级并 `plan_unavailable`，不回落全量 prompt；重规划选择失败退回“核心 ∪ 旧计划能力”。选择器返回的未知名字静默丢弃（检索提示），返回结构非法则按失败处理。
- 审计：选择调用复用 `model.called`，`purpose="tool_select"`，真实 token 计入现有成本；大目录的 `model.called` 附加 `disclosed` 名单。无新事件类型、无状态机、无计划 digest 变化。
- 重试时会并入被拒草案点名的合法能力；重规划并入当前计划用过的能力，避免上一次可见的能力突然消失。

**验收（2026-12-19 本机）**：新增 `tests/v9/test_tool_disclosure.py` 21 条正反用例，覆盖索引字段最小化/排序、围栏与注入字符、未知/非法选择、空选择、阈值下零变化、51 能力实测（选择器无 schema/Planner 只展开候选）、隐藏但合法能力仍可执行、选择器失败不回落全量、被拒重试提升、重规划成功/退路。全量 `pytest -q tests`：**273 passed, 1 skipped**；ruff/format/mypy/craftsmanship 五项门禁通过（15 条既有 WARN）。离线 eval：24/24（默认不含 4 条 MCP）。提交：Wave 1 `33a1115`、Wave 2 `bf07880`。

## 二十、E5 宏观多轮 Job（方案 B 一期，2026-12-19）

**状态**：✅ 一期核心完成（Wave 1–3）。范围：单进程、同步、串行 JobRunner；未做后台 worker、SSE、并发 Job、并行 Epoch、累计 token 硬预算。

**术语**：Job = 一条原始目标的宏观任务；Epoch = 一次完整普通 PES Run；Checkpoint = Epoch 完成后从 Run 事件确定性投影的阶段成果快照。

**事件与投影（`jobs.py`）**：

- 新增 `job.started / job.epoch_started / job.checkpoint / job.decided / job.finished`（`JOB_EVENT_TYPES`）。Job 事件只带 `job_id`，禁止携带 `run_id`，不进入 `RequestView` 的 Run 状态机；`EventStore.read(job_id=...)` 可按 Job 读取。
- 新增 `project_job()` → `JobView`（终态吸收、零模型）。`epochs_used` 在 `job.epoch_started` 即递增；`waiting_human/waiting_kind` 由 JobRunner 读当前 Run 状态补充，不复制到 Job 事件。
- `build_checkpoint(run_events, epoch, run_id, prior_digest)`：只读 completed Run；从 `RequestView` 取 passed steps、验证等级、产物、摘要；观测摘录按 600 字符上限；`digest = sha256(canonical body)`；`prior_digest` 串链。
- `format_checkpoint_context()`：有界（12000 字符）纯文本，明确标注“模型解读 untrusted”；调用方用 `checkpoint` / `job_checkpoint` 不可信围栏注入。
- `parse_job_decision()` + `decision_is_valid()`：只接受 `done/continue/blocked`；`done` 至少引用当前 Checkpoint 的真实 `step:<id>`（passed）或 `artifact:<id>`；`continue` 必须有 `next_focus`；非法 → 显式 `invalid_job_decision`。

**编排（`job_runner.py`）**：

- `JobSpec(goal, max_epochs=None)`；上限来自 `Budget.max_epochs = 3`，请求只能调低、不能超过；空 goal/非法上限拒绝且不落事件。
- `submit()` 写 `job.started` 后同步 `run()`；`run()` 是有界状态循环：开始 Epoch → 等 Run 终态 → completed 时构建 Checkpoint → 调继续决策器 → 写 `job.decided` → done/blocked 收口或 continue 启动下一 Epoch。达到硬上限仍 continue → `job.finished{failed, max_epochs_exhausted}`。
- Epoch 仍是 `PesPipeline.handle()` 的普通 Run：`RequestSpec` 新增可选 `context`（写进 `context.created.continuation_context`）与 `workspace_rel`（写进 `context.created.workspace_rel`，限制在当前数据根内）。Job Epoch 固定 `workspace_rel=jobs/<job_id>/ws`、`session_id=job:<job_id>`。
- `llm_plan` 新可选 `checkpoint_context`，经 `_fenced_text(tag="checkpoint")` 注入；原目标 `RequestSpec.text` 永远保持原文；`_replan` 同样带上一轮上下文。工具披露照常工作。
- 继续决策器系统提示与调用在 `job_runner._ask_decider`；调用记 `model.called{job_id, purpose:"job.decide"}`（不带 run_id），tokens/duration 为真实值并在 `JobView.model_calls` 可读。解析失败/模型失败 → `invalid_job_decision`，不续轮。
- Epoch 失败/取消直接传播：`epoch_failed:<reason>` / `cancelled`；Job 不在外层自动重试。未预期异常显式 `epoch_exception:<Type>` 收口。
- `decide()` 缺省取当前未决审批，转发 `PesPipeline.decide` 后继续同一 Epoch；`answer()` 转发澄清后继续同一 Run；`cancel()` 等审批时直接取消 run 并落 Job `cancelled`，重复取消幂等。当前 Epoch 非终态且非等待（如进程中断）时 `run()` 不复跑，保持可见。

**HTTP（wiring）**：`POST /jobs`、`GET /jobs/{id}`、`POST /jobs/{id}/decision`、`POST /jobs/{id}/answer`、`POST /jobs/{id}/cancel`；400 参数、404 未知、409 状态不对。`/jobs/` 进入 SPA 保留前缀，未知 Job 路由不回落 HTML。`PesApp.jobs`/`build_pes` 装配 JobRunner，`reload()` 同步新 pipeline。

**Wave 提交**：W1 `92d0dbd` 事件/投影/Checkpoint；W2 `6161f33` 有界 JobRunner + 上下文 + 决策；W3 `abf6ae7` 审批/澄清/取消/API；W4 文档。

**测试（真实行为，非空断言）**：`test_jobs.py`（事件作用域/拒 run_id、终态吸收、真实 Run 生成 Checkpoint、确定性 digest、上下文边界、决策证据正反例）；`test_job_runner.py`（两轮真实文件写入→共享工作区读回完成、max_epochs 硬停、blocked/非法决策、Epoch 失败不重试、非法上限）；`test_job_control.py`（审批暂停→批准同一 Epoch 完成、澄清→回答不新开 Epoch、等审批取消幂等、HTTP submit/get/decision/errors）。全量：**292 passed, 1 skipped**；ruff/format/mypy/craftsmanship 通过（17 条 WARN，含既有）；离线 eval 24/24。未做真实 LLM 的在线验收；未做 SSE/异步。

## 二十一、E5 长任务记忆（M1–M3，2026-12-19）

**状态**：✅ 已完成。目录集中在 `src/jagent/pes/job_memory/`（`models.py` / `state.py` / `context.py` / `rollup.py` / `__init__.py`），测试集中在 `tests/v9/test_job_memory.py`。

- M1 ✅：`TaskState` + `build_task_state(JobView)`；`assemble_context_pack()` 有界 Context Pack；Job Epoch 通过 `RequestSpec.use_session_memory=False` 关闭通用 session memory 的读与写，只使用 Job 自己的记忆；普通对话不受影响。
- M2 ✅：`job.rollup` 事件 + Rollup（默认未压缩叶子超过 3 个时压缩旧叶子；优先模型带引用摘要 `generated_by:"llm"`，非法/失败回退模板 `"template"`，`model.called{purpose:"job.rollup"}` 记账；同级顶层 Rollup 超阈值自动合并为高级 level，O(log n) 顶层节点；`validate_rollup` 拒绝篡改、层级/覆盖/引用/prior 错）。不删原始事件。`JobView.rollups`。
- M3 ✅：`retrieve_evidence(view, "epoch:n/step:id"|"artifact:id")` 按参考回查旧叶子观测摘录/产物元数据；真实 8-Epoch 集成测试验证自动 Rollup 后上下文仍 ≤5000 字符且早期 `epoch:1/step:t1` 保留；真实 LLM 2-Epoch 回归仍通过。
- Checkpoint additive 扩展：passed step 带 `capability`/`side_effect`；`attempts` 记录非通过步骤；旧 Checkpoint 缺字段兼容为空/unknown。
- 配置：`job_context_chars = 12000`、`job_rollup_after_epochs = 3`。
- 明确未做：向量检索、把 Job 最终结果回写用户对话、跨 Job 记忆共享。
- 验收：`test_job_memory.py` 9 条（真实行为/正反例，含 60-Epoch 压缩预算压力、模型 Rollup、非法回退、多级 level 合并）；全量 **307 passed, 1 skipped**；ruff/format/mypy/craftsmanship 通过。
- 自检修复（2026-12-19）：Context Pack 原来一元 `clip` 可能被线性增长旧账本挤掉最新细节与 Rollup 历史；改为固定比例为最新细节/Rollup 预留预算，剩余给账本，新增 60-Epoch 压力回归。`validate_rollup` 增加 `prior_rollup_digest` 链一致性检查与坏 prior 反例。

## 二十二、用户对话压缩 + 并发读锁 + Rollup 完整化（2026-12-19）

- ✅ `PesState` 所有读方法（session/shared/writeback/conversation）与写共用 `RLock`，修复并发读未加锁；新增 8 线程并发读写回归 `test_session_memory.py::test_state_serializes_concurrent_session_shared_writeback_reads`。
- ✅ 对话完整压缩器：新增 `src/jagent/pes/conversation_memory.py`（独立于 job_memory），`conversation_memory` 表，滚动摘要 + facts/preferences + recent turns，阈值/水位、模型压缩（真实 tokens 记 `conversation_compact`）、非法输出不覆盖旧记忆；`_memory_digest` 注入围栏。`tests/v9/test_conversation_memory.py` 3 条（阈值压缩后旧原文不再入 prompt/事实与摘要注入、非法输出不污染、Job 不读写对话记忆）。
- ✅ Rollup 完整化：`job_memory/rollup.py` 支持可校验的模型摘要+模板回退、多级同级合并、`level`/连续覆盖/引用/prior 验证；`job_runner._maybe_rollup` 循环合并、`_make_rollup` 记账 `job.rollup` tokens。新增模型 LLM Rollup 成功断言、20-Epoch 多级压缩单测。
- 配置：`job_context_chars=12000`、`job_rollup_after_epochs=3`、`conversation_recent_turns=4`、`conversation_compact_after_turns=12`、`conversation_compact_chars=4000`、`conversation_memory_chars=12000`。
- 验收：全量 **307 passed, 1 skipped**；ruff/format/mypy/craftsmanship 通过（20 WARN，均非阻断）。真实 LLM 回归未重跑（本轮为 deterministic ScriptedModel/本地并发测试）；上一轮真实 2-Epoch 回归仍作为独立记录保留。

## 二十三、累计证据作用域与动作级证据（2026-12-19）

真实 LLM 四阶段 Job 触发了 `invalid_job_decision`。复放确认：decider 引用了 Context Pack 中真实存在、
已提交的旧 Epoch artifact，而校验器只接受当前 Checkpoint 引用。同时 Epoch 局部 Summary 被误当成累计进度，
且证据没有 args，Planner 无法知道哪个 phase 文件已写，导致重复写 phase1。

- **阶段一 `3f0402f`**：`DecisionEvidenceScope` 统一 presenter/validator 证据域；累计引用可含旧 Epoch 的
  `epoch:n/step:id` 与 artifact；`done` 仍要求当前 Epoch 证据；新增 `DecisionRejection` 与
  `job.finished.decision_error`（code/invalid_refs/reply_excerpt）。`tests/v9/test_job_runner.py` 增真实旧引用
  回归，`test_jobs.py` 覆盖 done 旧证据拒绝与非法引用原因。
- **阶段二**：`build_checkpoint` 的 passed step additive 增加脱敏限长 `args_excerpt` 与 `args_digest`
  （PII 规则 + 通用 secret redaction；长 content 先逐值截断并优先短标识字段）；旧 Checkpoint 缺省兼容。
  `TaskState.EvidenceRecord`、`ContextPack` 累计索引、latest Checkpoint detail、Rollup template/LLM prompt
  都带入动作参数摘要，并明确“局部 Summary 不代表累计进度”。`README`/架构文档记录该契约。
- 验收：全量 **312 passed, 1 skipped**；ruff/format/mypy/craftsmanship 通过。真实 LLM 重跑四阶段 Job
  `job_49d8f9431b6c`：4 Epoch 决策 `continue/continue/continue/done`，Epoch2–4 均引用之前 Epoch 的
  artifact 并通过校验；`decision_error` 0 次；Planner 每轮分别写 phase1→2→3→4，无重复；LLM Rollup
  generated_by=llm，明确累计已写 phase1/2；最终 completed，四个文件内容正确。耗时 77s，14 次模型调用
  （54,150 input / 2,182 output tokens）。证据：`.dsh_tmp/live-llm-work/live_job_v2_result.json`。

## 二十四、P1：Summary 作用域、实际绑定证据与记忆 Eval（2026-12-19）

按 AGENTS 五步设计确认后分三个 Wave 实施：

- **P1-A `65ae435`**：`RequestSpec.summary_scope="request"|"epoch_delta"`，非法值 fail-closed。JobRunner
  传 `epoch_delta`，写入 `CONTEXT_CREATED.summary_scope`、`SUMMARY_RENDERED.scope` 与
  `Checkpoint.summary.scope`（旧缺省 request）。Epoch 专用 Summarize system 只报告本轮，模板说“本轮”；
  decider system 明确局部 Summary 不代表累计进度，累计以 Evidence Index/本轮 verified steps/artifacts 为准。
- **P1-B `0cea7e9`**：新增 `pes/evidence.py` 集中脱敏/有界摘要/digest；Executor 在绑定+coercion 后把
  `bound_args_excerpt/digest` 写入 `STEP_FINISHED`。Checkpoint 优先 bound，带 `args_source`、`effect_key`
  （tool/args_digest/artifact_ids）；旧 STEP_FINISHED 无字段回退 declared。TaskState/Context/Rollup 展示来源。
- **P1-C `d00facd`**：`eval/job_memory.py` + `JobMemoryCase` + `load_job_memory_cases` +
  `run_job_memory_suite`，`EvalCaseResult.metrics` additive。`evals/job_memory/cases.json` 5 个离线 case
  （旧引用接受/伪造拒绝/绑定与 effect/LLM Rollup/脱敏）和 `scripts/run_job_memory_eval.py`；全通过 5/5。
- 门禁：全量 **318 passed, 1 skipped**；ruff/format/mypy/craftsmanship 通过（20 WARN 基线）。
- 真实 LLM 回归（30 能力默认实例，`max_steps=1, max_epochs=6, job_rollup_after_epochs=2`）：Job
  `job_26764453454e` completed / 4 Epoch / decisions continue,continue,continue,done / elapsed 74.49s /
  13 次模型调用 43,936 input + 1,292 output。四个 Epoch `summary.scope=epoch_delta`；每轮 Summary 只说
  “本轮执行步骤 t1 ... 本轮围栏事实仅包含该步骤，未涉及其他阶段”，不再错误声称 phase1 未创建。
  四个 passed step `args_source=bound`，effect_key 互不相同；真实 LLM Rollup level1 covers1–2 正确累计。
  四个 phase1–4 文件内容正确。证据：`.dsh_tmp/live-llm-work/live_job_p1_result.json`。

## 二十五、待办补充（2026-12-23）

- **系统默认提示词配置化（✅ 已完成，2026-12-24）**：已将分散在 `planning.py`、`job_runner.py`、`summarize.py`、`job_memory/rollup.py` 的默认系统提示词统一收敛到 [prompts.toml](file:///D:/Project/JAgent/src/jagent/pes/config/prompts.toml)，由 `pes/prompts.py` + `Config.prompts` 统一加载并纳入 `Config.hash`（`test_prompts_config.py`）。
- **模型推理/思考开关适配（✅ 已完成，2026-12-24）**：在 `src/jagent/pes/model.py` 中补齐 DeepSeek 官方接口的 `thinking: {"type": "disabled"}` 与 `reasoning_effort` 适配，并支持 400 自动剥离被拒字段重试（`test_model_thinking.py`）。
- **`irreversible` 工具超时重试与 MCP 超时对齐（✅ 已完成，2026-12-24）**：在 `commitment.py` / `execute.py` 中禁止 `irreversible` 副作用工具 `timeout` 原地盲目 `transient` 重试 3 次（直接交回 `replan`），并在 `adapters/mcp.py` 中将 HTTP 超时与入参 `timeout_s` 对齐（`test_irreversible_timeout.py`）。
- **MCP 单服务独立启停接口（✅ 已完成，2026-12-24）**：新增 `POST /api/environments/{env_id}/deactivate`（与 `activate` 对称），并解除前端「工具与 MCP」页单服务开关置灰（`test_environments_api.py`）。
- **MCP 编辑服务与连通性测试完善（✅ 已完成，2026-12-24）**：完善 `PUT /api/environments/{env_id}`（支持清空 `note`、返回更新后 `environment`），并补齐 `POST /api/environments/{env_id}/ping` 真实 MCP 握手连通性测试接口，前端已恢复编辑与「测试」按钮。

## 二十六、v1.0 本地自托管收口（2026-12-25）

- **共享 MCP 凭据库与统一鉴权注入器（✅ 已完成）**：新增 [auth.py](file:///D:/Project/JAgent/src/jagent/pes/auth.py)（`CredentialStore` + `apply_auth`）与 `/api/credentials` 增删改查接口，支持 `none` / `bearer` / `header` / `query` / `basic` 与 `.env` 引用，前端「工具与 MCP」新增「凭据管理」页签。
- **接口测试与确定性工具链（✅ 已完成）**：新增 `apifox.export_folder`（递归子目录导出）、`test.run_pytest`（安全注入凭据 + JUnit XML 报告）、`http.probe`（只读 GET/HEAD 探活与脱敏），并打通 `code_runner` 与会话工作区双向同步。
- **工作台实时 SSE 流式推送（✅ 已完成）**：新增 [chat_stream.py](file:///D:/Project/JAgent/src/jagent/pes/chat_stream.py) 与 `POST /chat/stream`，前端实时展示阶段/步骤进度与流式 Markdown 正文。
- **本地一键启动、Docker 与 S1 示例（✅ 已完成）**：新增 `scripts/start_local.ps1` / `start_local.sh`、`Dockerfile` / `docker-compose.yml` 与 `examples/providers/sample-api-health/capabilities.toml`。

## 二十七、Eval 评测体系演进路线（方案 B → 方案 C）

当前已按**方案 B**完成结构化现场采集（`EvalCheck`、`actual_output`、`trace_steps`、`tokens_cached`）、A/B Diff 接口与四层可读工作台，并在契约与 UI 中预留了平滑演进到**方案 C**的扩展点：

1. **`LLM-as-Judge` 语义打分器（待实施）**：复用 `EvalCheck(grader_type="model", score=0.0~1.0)` 与 `EvalExpectation` 扩展，为开放式总结/分析类任务提供语义一致性评分，与确定性 `code` 打分器并排展示。
2. **`pass^k` / `pass@k` 多次采样稳定性评测（待实施）**：复用 `EvalCaseResult.trials / passed_trials` 与 `EvalReport.meta["trials"]`，支持对不稳定在线用例跑 `k=3~5` 次并统计稳定通过率（`pass^k`）与峰值能力（`pass@k`）。
3. **线上失败会话一键转为 Eval 用例（✅ 已完成，2026-12-26，`222462c`）**：复用 `EvalCase.source="promoted_from_run"|"promoted_from_job"` 与 `source_id`，在观测中心「运行活动」或工作台失败卡片上增加 `POST /api/analytics/evals/promote` 一键沉淀回归用例。


## 二十八、架构演进路线：Workflow（PES）与闭环探索融合（2026-12-26）

> 架构共识：控制流底层由 Loop / DAG / Tree 与 Append-Only EventStore 构成。受控内部业务与确定性流水线适合强契约 PES（可审计、硬审批、预算可控）；面向不可控外部世界（公网检索、第三方脏接口、开放探索）需要快闭环 ReAct 与强上下文工程。当前 JAgent 已具备「外层 PES + 内层有界子代理（`BoundedExplorer` / `CodeRunner`）」雏形，后续按真实场景撞墙再分步演进：

1. **近期 · 场景沉淀（待实施）**：将高频确定性工作流（如 Apifox 接口回归、固定数据巡检、业务报表）封装为标准 `SKILL.md` 技能包与配套 Eval 用例，优先把现有强契约 PES 底座用穿、用稳。
2. **中期 · `BoundedExplorer` 升级为「全只读闭环探索器」（待实施）**：不推翻外层 PES，放开 `BoundedExplorer` 调用全部已标记 `readonly` 的外部 MCP（如高德、Exa、Context7、DeepWiki），使开放式/脏数据查询在有界快闭环内自主纠偏（例如发现地名歧义立刻换词重查），再将干净结构化结论交回外层工作流。
3. **远期 · 控制平面下双 Worker 共存（Agent OS，待按需评估）**：若未来存在大量纯自由对话或交互式编程需求，在现有 `EventStore`、审批门禁（含 30s 超时）、`ToolExecutor` 与技能/记忆底座之下并列接入受控 `ReActWorker`（支持 `SKILL.md` 声明 `engine: pes` 直通确定性流，默认开放探索走闭环）。
