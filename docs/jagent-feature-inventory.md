# 后端功能清单 · 前端接线 TODO

> 口径：**按代码判断**，不看路由列表。路由在 ≠ 功能通；有 emit 点 ≠ 有调用方。
> 扫描范围：`src/jagent/pes/**/*.py`（37 个路由、36 个模块、9,817 行）。
> 结论：**后端能力基本齐了，缺的是 5 处"半成品"（不是新功能，是没接完）＋ 前端的展示**。

---

## 一、后端实际支持的功能（已实现，不用再写）

### 1.1 Planning（`pipeline._planning_phase` + `planning.py`）

| 功能 | 代码证据 | 状态 |
|---|---|---|
| LLM 拆任务（1 次调用） | `planning.py:llm_plan` | ✅ |
| 推理型模型输出解析（先思考后 JSON） | `planning.py:parse_json_object` 逐个 `{` 试 `raw_decode` | ✅ |
| 6 项契约校验 | `planning.py:check_draft`（能力/args 键/必填/deps 存在/无环/数量/key 唯一） | ✅ |
| 被拒重问 ≤3 次 | `pipeline.py:220-250` + `plan.rejected` | ✅ |
| **澄清出口** | `planning.py:PlanningResult.kind="clarify"` → `clarify.asked` | ✅ |
| **澄清后续跑（同一 request）** | `pipeline.answer()`；实际验证：`test_clarify_then_answer_same_request` | ✅ |
| 模型不可用降级 | 捕获 `ModelUnavailable` + `ModelCallFailed` | ✅ |
| 冻结 + 能力/工具双快照 | `FrozenPlan.capability_snapshot` + `tool_snapshot` | ✅ |

### 1.2 Execute（`execute.py` + `harness/`）

| 功能 | 代码证据 | 状态 |
|---|---|---|
| 拓扑排序执行 | `execute._order` → `planning._topological` | ✅ |
| 合同快照复核（派发前） | `executor.run_step` → `verify_contract(frozen, specs)` | ✅ |
| 跨步参数绑定 `{{t1.data.0.thscode}}` | `executor._bind_value`（含唯一容器自动下钻） | ✅ |
| 沙箱执行 + 产物落盘 + 观测裁剪 | `executor._invoke/_write_artifacts/_observations` | ✅ |
| **读回对账**（写后读内容、删后校验不存在） | `executor._read_back_observation` | ✅ |
| 断言判定（4 个后置条件） | `harness/verify.py` | ✅ |
| 失败三分类 | `harness/classify.py` → transient/assertion/deterministic | ✅ |
| **承诺裁决**（retry/repair/replan/abandon/escalate） | `execute._decide` + `commitment.decided` | ✅ |
| 阈值随并行度调整 | `CommitmentPolicy.threshold_for(parallelism)` | ✅ |
| 有界修订 ≤`max_revisions` | `pipeline._replan` + `plan.revised{damage,invalidated}` | ✅（未验收） |
| 审批挂起（不可逆自动 gated） | `execute._needs_approval` + `approval.requested` + `run.suspended` | ✅ |
| 恢复续跑（不重算计划） | `pipeline.decide` → `fold(events)` → 续跑 | ✅ |
| 取消（步间协作） | `pipeline.cancel` + `execute._cancelled` + `run.cancelled` | ✅（未验收） |

### 1.3 Summarize + 写回（`summarize.py` + `state.py`）

| 功能 | 代码证据 | 状态 |
|---|---|---|
| 事实包围栏（数据不是指令） | `summarize.llm_summary` + `llm_text.make_fence` | ✅ |
| 理由分级 `sourced` / `inferred` | `types.Reason`；sourced 必须指向已通过步 | ✅ |
| 无源则退模板（I9） | `summarize._parse` → `template_summary` | ✅ |
| 模型故障退模板 | 捕获 `ModelUnavailable`/`ModelCallFailed` | ✅ |
| **条件写回**（有副作用才写） | `pipeline._summarize_phase` → `plan.has_side_effect()` | ✅ |
| 写回白名单 + DB CHECK | `state.target_allowed` + `CHECK (target='content_status' OR target LIKE 'kv/%')` | ✅ |

### 1.4 底座

| 功能 | 代码证据 | 状态 |
|---|---|---|
| append-only + digest 链 + seq CAS + 终态吸收 | `harness/store.py` / `writer.py` | ✅ |
| 事件投影（12 类 + 计划尝试/产物/预算/非法转移） | `projection.py` | ✅ |
| 能力矩阵 + 4 Provider | `capability.py` / `providers.py` | ✅（subagent 空） |
| MCP 工具发现与调用 | `adapters/mcp.py`（同花顺 23 个工具实测） | ✅ |
| 环境存储（MCP 服务 + 凭据 + 启停 + 掩码） | `environments.py` + `wiring.PesApp.reload()` | ✅ |
| **改配置热重载能力矩阵** | `reload()`：28 → 5（全停）→ 7（只启 meta）实测 | ✅ |
| 能力清单生成（索引/章节/覆盖度） | `knowledge.py` | ✅ |
| 日志环形缓冲 + SSE | `logs.py` + `/api/logs/stream` | ✅ |
| 配置外置 + hash | `config.py`（budget/protect/mcp/redact） | ✅ |
| 沙箱（命令白名单/路径逃逸/环境清洗/删除守卫） | `harness/sandbox.py` | ✅ |
| SPA 托管 + 深链回落 | `wiring.py` 末尾 `/ {full_path}` + `Accept` 判断 | ✅ |

---

## 二、半成品：接口在、功能没闭环（**这 5 条才是真的待办**）

| # | 问题 | 代码证据 | 影响 |
|---|---|---|---|
| **H1** | **记忆只读不写** | `session_put` / `shared_put` 定义后**零调用**（全仓扫描各 1 处＝定义处）；`_memory_digest` 读的永远是空表 | `/sessions/{id}/memory` 永远返回 `{}`；Planning 拿不到历史记忆 |
| **H2** | **预算完全不生效** | `BUDGET_CONSUMED` 有枚举/fold/writer 方法，但**从不 emit**；`budget.exhausted` 全仓 0 处；`max_wall_s` 只在 contracts 里被校验类型，**从不参与执行** | 跑多久都不会自行中止；`/requests` 的 `budget` 永远是空对象 |
| **H3** | **规则快路径空转** | `rule_plan` 读 `config.pes_rules`，而 `Config` **没有这个字段**（`getattr(..., ())`）→ 恒返回 `None` | 模型挂掉时只能 `plan_unavailable`，没有规则兜底；`plan.degraded` 实际只在 `llm_exhausted` 时出现 |
| **H4** | **审批指纹不做对账** | `payload_hash` 在 `execute._request_approval` 记录、`fold` 存进 `approved_hash`，但 `pipeline.decide` **恢复时不比对** | "批准的是 A、执行的是 B" 防不住（挂起期间计划若被改，批准照样生效） |
| **H5** | **范式分派没实现** | `execute` 只按 flow 跑；`paradigm="bounded"/"agent"` 只在类型与 Provider 里出现 | 有界内循环、专业型子 Agent 都还不能用（F1 扩展口只有壳） |

### 另有 6 处"实现了但没验收"

| # | 项 | 现状 |
|---|---|---|
| V1 | `replan` 路径 | 代码可达，两条验收链路都没触发过 |
| V2 | `cancel` | 代码可达，无测试 |
| V3 | `kv/*` 写回分支 | 白名单支持，pipeline 只发 `content_status` |
| V4 | 技能 | 路由返回空形状，无实现 |
| V5 | 产物读取 | `ArtifactStore.get_bytes` 只有内部调用，**没有 HTTP 通道** |
| V6 | 兼容层 4 个端点 | 前端声明了 `/api/runs/{id}/events`、`/timeline`、`/api/flow/topology`、`/api/metrics/session`，**后端没有**；前端也从没调用过（死声明） |

---

## 三、前端现状：已接线 / 只有文案 / 没有入口

### 3.1 已接线（能用）

对话与澄清、批准/拒绝、取消、运行列表、运行台（含控制面）、证据、导出、会话列表、对话流、日志（历史+SSE）、MCP 服务增删改启停、能力清单、关于页。

### 3.2 **只有文案，功能没变**（本轮实际改动）

| 页面 | 本轮改了什么 | 没做什么 |
|---|---|---|
| MCP 服务 | 标题/描述/toast/表头/弹窗文案；隐藏 Headers 与 TLS 输入 | 表单 state 里仍带着 `headers`/`tls_allow_self_signed` 并发送（后端忽略） |
| 能力清单 | 文案；**去掉了必须选环境才渲染的门** | 没接 `/capabilities?view=planner`（给模型看的那份投影） |
| 技能 | 整页改成"规划中"说明页 | 没有实现 |
| 运行详情 | 新增**控制面卡片**（阶段耗时/模型分布/计划修订/裁决/写回） | `plan_rejections` 只显示计数，没展开拒绝原因 |

> **重要**：控制面卡片是**显示**，不是新功能——数据全部来自后端已有事件；本轮没有给后端加任何业务能力。

### 3.3 后端有、前端无入口

| 后端能力 | 端点 | 前端 |
|---|---|---|
| 原生请求视图 | `GET /requests/{id}` | 未用（走 `/runs/{id}` 兼容层） |
| 阶段/裁决原始轨迹 | `GET /requests/{id}/trace` | 未用（部分进了控制面） |
| **原始事件流** | `GET /requests/{id}/events` | **无入口** |
| **能力矩阵（planner 视图）** | `GET /capabilities?view=planner` | **无入口** |
| **写回内容** | `GET /requests/{id}/writeback` | **无入口**（只显示 digest） |
| **会话记忆** | `GET /sessions/{id}/memory` | **无入口**（且 H1 导致为空） |
| **产物内容** | 无端点 | 无入口（V5） |
| 原生创建/答复/取消 | `/requests*` | 未用（走 `/chat`、`/runs/*`） |

---

## 四、TODO（按"接线成本 × 价值"排序）

### P0 · 先把半成品收口（**后端小改，不是新功能**）

| # | 任务 | 改动面 | 为什么是 P0 |
|---|---|---|---|
| T1 | 记忆写入：Summarize 之后把 `conclusion` 写会话记忆；共享记忆留 hook | `pipeline._summarize_phase` + `state` | H1 让"三级记忆"名不副实 |
| T2 | 审批指纹对账：`decide` 时比对 `payload_hash` 与当前 `step.args` | `pipeline.decide` | H4 是安全缺口 |
| T3 | 预算生效：每步后 emit `budget.consumed`；超 `max_wall_s`/`max_steps` 置 `failed{budget_exhausted}` | `pipeline._execute` | H2 让"预算"成为装饰 |
| T4 | 规则兜底接线或删除：要么给 `Config` 加 `pes_rules`，要么删 `rule_plan` 与 `plan.degraded` | `config.py` / `pipeline` | H3 是 façade |
| T5 | 补验收：replan / cancel 各一条链路 | `tests/v9` | V1/V2 无证据 |

### P1 · 前端接线（后端已就绪，纯显示）

| # | 任务 | 用哪个端点 |
|---|---|---|
| T6 | 控制面展开"被拒原因"（点击展开校验错误） | `/api/runs/{id}/console` 的 `control.plan_rejections` |
| T7 | 原始事件查看器（表格 + 过滤） | `GET /requests/{id}/events` |
| T8 | 写回内容查看 | `GET /requests/{id}/writeback` |
| T9 | 记忆查看（等 T1） | `GET /sessions/{id}/memory` |
| T10 | 能力矩阵 planner 视图（"模型看到的是什么"） | `GET /capabilities?view=planner` |
| T11 | 产物内容查看（需先加后端端点） | 新增 `GET /requests/{id}/artifacts/{aid}` |

### P2 · 清理

| # | 任务 |
|---|---|
| T12 | 删掉前端 4 个死声明（`pollEvents`/`timeline`/`flowTopology`/`sessionMetrics`），或补后端 |
| T13 | 环境表单：把 `headers`/`tls_allow_self_signed` 从 state 与请求体里真正去掉 |
| T14 | 技能页：等"技能 = 能力预设组合"定义后再做 |

### P3 · 真正的新功能（明确不在"接线"范围）

bounded/agent 范式运行时（H5）、知识库 Kernel、多租户、A/B 分流、产物 DAG。

---

## 五、如何自证（不打开 UI 也能验）

```bash
# 能力矩阵（planner 视图只应有 4 个字段）
curl -s "localhost:8021/capabilities?view=planner" | head -c 300

# 控制面：执行阶段必须 0 次模型
curl -s localhost:8021/api/runs/<run_id>/console | python -c "import sys,json;print(json.load(sys.stdin)['control'])"

# 记忆（当前必为空 → H1）
curl -s localhost:8021/sessions/s_demo/memory

# 写回（纯读任务应为空 → 条件写回生效）
curl -s localhost:8021/requests/<run_id>/writeback
```

---

## 六、一句话总结

- **后端不需要再写功能**：三段式、承诺策略、审批、写回、能力矩阵、环境热重载都已实现并实跑过。
- **要补的是 5 处收口**（记忆写入、预算生效、规则兜底、审批对账、范式分派），它们不是新功能，是"接口在了但没接完"。
- **前端要做的是接线**：原始事件、写回内容、能力矩阵、记忆、产物内容——**后端全都有，缺的是入口**。
- **本轮改的是文案**：界面不再说错话，控制面卡片把 PES 的卖点（执行阶段 0 次模型、计划修订、裁决）显示出来，但没有新增任何业务能力。
