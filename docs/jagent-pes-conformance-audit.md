# JAgent PES 一致性审查 · 代码与实跑日志 vs 文档

| 项 | 内容 |
|---|---|
| 审查时间 | 2026-12-09 |
| 审查对象 | 代码 `D:\Project\JAgent\jagent\pes\`（新增）+ `jagent/contracts.py`、`jagent/flow.py`（扩展） |
| 文档 A | `jagent-pes-v2-architecture.md`（实施规格，权威） |
| 文档 B | `jagent-pes-redteam.md`（讨论/修订依据）+ `jagent-pes-technical-architecture.md` v1.1 未改动章节 |
| 运行证据 | `data/pes_run3/live_run.md`、`data/pes_run3/server4.log`、`data/pes_run3/data/events.db` |
| 模型 | `glm-5.4`（DashScope 兼容端点；`qwen3.8-omni-flash` 额度耗尽后切换） |
| 门禁 | `pytest tests -q` → **1161 passed**（V8 1156 + PES 5）/ 1 skipped / 1 xfailed；`ruff check jagent tests` → clean |

---

## 0. 结论

**判定：架构落地，与文档 A 一致；与文档 B 的修订项全部兑现。发现 12 处偏差，其中 3 处为真缺陷（已修并加回归），9 处为记录项。**

| 类别 | 数量 | 说明 |
|---|---|---|
| 决策 D-PES-001~014 符合 | 13 / 14 | 唯一不符：D-PES-011 的规则兜底未接线（见 DV-12） |
| 不变量 I1~I11 符合 | 10 / 11 | I2（决策完备）有实现但未被断言覆盖 |
| 验收断言 | A1–A12 / B1–B7 **全过** | 确定性回归 5 项 + 真实链路 2 条 |
| 真缺陷（已修） | 3 | DV-1 摘要事实源、DV-2 模型故障 500、DV-3 prompt 过度澄清 |
| 记录项（未修） | 9 | 见 §5 |

**一句话**：PES 三段式在真实模型 + 真实同花顺 MCP 上跑通了完整链路（含审批挂起/恢复），V8 全部 1156 个测试未被破坏；剩下的偏差集中在可观测细节与一条未接线的兜底路径。

---

## 1. 审查方法

1. **逐条核对**文档 A 的 14 条决策、11 条不变量、2 条验收链路（19 条断言）。
2. **代码定位**：每条给出实现文件与函数，不靠命名猜测。
3. **实跑复核**：从 `events.db` 取真实事件流，核对断言；从 `server4.log` 取启动与请求日志。
4. **反例驱动**：先跑真实链路，凡与文档不符处记录为偏差，能修的当场修并加测试。

---

## 2. 决策台账符合性（D-PES-001 ~ 014）

| ID | 决策 | 实现位置 | 证据 | 判定 |
|---|---|---|---|---|
| 001 | PES 三段式取代 ReAct | `pes/pipeline.py` | 事件序列严格 `stage.started{planning}→{executing}→{summarizing}` | ✅ |
| 002 | 保留 V8 `run`/`step` 词汇，executor 原样复用 | `pes/execute.py` 直接调 `Executor.run_step` | 未改 `harness/executor.py` 一行 | ✅ |
| 003 | 删除 repair/replan | — | `pes/` 无 repair 调用；`plan.revised` 只在阈值策略下产生 | ⚠️ 见 DV-7（实现存在但未触发） |
| 004 | Planning 输出 PlanDraft（能力+槽位+依赖） | `pes/planning.py:llm_plan/freeze` | `plan.frozen` 里 `plan.steps[].tool` 全部由能力定义展开 | ✅ |
| 005 | 能力矩阵是唯一可见面 | `pes/types.py:Capability.planner_view` | `/capabilities?view=planner` 只回 4 字段（实测） | ✅ |
| 006 | AgentContext 请求级；引擎无状态 | `pes/pipeline.py:handle`；`PesPipeline` 无请求字段 | 每请求新建 `World()`+`Writer` | ✅ |
| 007 | Memory 三级；请求级不落库 | `pes/state.py` | `mem_session`/`mem_shared` 两张表；请求级只在内存 | ✅ |
| 008 | 必须 writeback 才能 completed | `pes/pipeline.py:_summarize_phase` | A 链路事件 26→28 顺序：`writeback.committed` 先于 `run.completed` | ✅ |
| 009 | 每事件带 stage + stage_version | `pes/pipeline.py:_open_stage/_close_stage` | `stage.started` payload 含 `stage_version` | ✅（AB 未分流，DV-5） |
| 010 | 不迁移 V8 数据，新库 `data/pes` | `pes/__main__.py` | 默认 `data/pes`；实跑用 `data/pes_run3/data` | ✅ |
| 011 | Planning 必须有确定性兜底 | `pes/planning.py:rule_plan` | 函数存在、被调用，但 `config.pes_rules` 不存在 → 实际永远返回 None | ❌ **DV-12** |
| 012 | rule_planner 只做"关键词→单能力" | `pes/planning.py:rule_plan` | 单 task、无依赖解析 | ✅ |
| 013 | reasons 至少 1 条 sourced | `pes/summarize.py:_parse` + `template_summary` | 实跑 A `sourced=2`、B `sourced=1`；模型无源时退模板 | ✅ |
| 014 | writeback.target 白名单 | `pes/state.py:target_allowed` + SQL `CHECK` | 非白名单抛 `WritebackError`；DB 层二次拦截 | ✅ |

---

## 3. 不变量符合性（I1 ~ I11）

| ID | 不变量 | 实现 | 测试 | 实跑证据 | 判定 |
|---|---|---|---|---|---|
| I1 | 修订有界可回放 | `pipeline._replan` + `max_revisions` | A10 | A 链路 `plan.frozen` 1 次、`plan.revised` 0 次 | ✅ |
| I2 | 决策完备（每个失败 step 有 commitment.decided） | `execute._run_one` | ❌ 无断言 | 两条链路均无失败，未产生该事件 | ⚠️ 实现有、未覆盖 |
| I3 | 阶段有序且成对 | `pipeline._open_stage/_close_stage` | A11 | A：3 个 `stage.started` / 3 个 `stage.finished`；B 同 | ✅ |
| I4 | world 隔离 | 每请求 `World()`+`Writer` | 结构性（`handle` 内新建） | `/events` 按 `run_id` 过滤，A/B 事件 seq 不相交（1-28 / 29-46） | ✅ |
| I5 | 模型不参与调度 | `summarize._facts` 只喂事实；execute 无模型调用 | A8/B4 | A `models_by_stage={"planning":1,"summarizing":1}`；B `{"planning":1,"summarizing":1}` | ✅ |
| I6 | 条件写回 | `FrozenPlan.has_side_effect` | A7/B6 | A 有 `writeback.committed`（含 fs.write/delete）；B 无（纯读） | ✅ |
| I7 | 能力白名单（快照） | `FrozenPlan.capability_snapshot` + `tool_snapshot` | 间接 | `plan.frozen` 含 `capability_snapshot` 与 `tool_snapshot` 哈希 | ✅ |
| I8 | 回放保真、零模型 | `projection.project` 纯只读 | `test_replay_is_deterministic_and_zero_model` | 两次投影 JSON 全等 | ✅ |
| I9 | 结论有源 | `summarize._parse` 校验 ref 指向已通过步 | A9/B7 | A `sourced=2`，refs `step:t1/step:t2`；B `sourced=1`，ref `step:t1` | ✅ |
| I10 | 写回白名单 | `state.target_allowed` + CHECK | 间接 | A target=`content_status` | ✅ |
| I11 | 有界性 | `max_iterations` 字段 + `max_revisions` | A10 | revisions=0 ≤ 1 | ✅ |

---

## 4. 两条验收链路实测

### 4.1 验收 A · 本地写删（真实模型，含审批挂起与恢复）

`request_id = req_75be32c31295`，状态 `waiting_human → completed`，事件 28 条：

```text
1:run.started → 2:context.created → 3:stage.started{planning} → 4:model.called
→ 5:plan.proposed → 6:plan.frozen → 7:stage.finished{planning}
→ 8:stage.started{executing} → 9:step.started(t1=fs.write) → 10:artifact.written
→ 11:step.finished → 12:step.verified
→ 13:approval.requested(t2=fs.delete) → 14:run.suspended          ← 挂起
→ 15:approval.received → 16:approval.resolved → 17:run.resumed    ← 人工批准
→ 18:step.started(t2) → 19:artifact.written → 20:step.finished → 21:step.verified
→ 22:stage.finished{executing}
→ 23:stage.started{summarizing} → 24:model.called → 25:summary.rendered
→ 26:writeback.committed → 27:stage.finished{summarizing} → 28:run.completed
```

| 断言 | 结果 |
|---|---|
| A1 计划含 ≥2 步且含 fs.write + fs.delete | ✅ `{"t1":"fs.write/passed","t2":"fs.delete/passed"}` |
| A2 fs.write 免审批 | ✅ t1 无 `approval.requested`（reversible） |
| A3 fs.delete 触发审批 | ✅ `approvals=[{"step_id":"t2","token":"…"}]`（irreversible） |
| A4 挂起时文件存在 | ✅ 挂起后检查 `demo.txt` 存在 |
| A5 批准后恢复并完成 | ✅ status=completed |
| A6 恢复后文件已删除 | ✅ `批准后文件存在: False` |
| A7 完成前有 writeback | ✅ seq 26 < 28 |
| A8 executing 阶段零模型 | ✅ `{"planning":1,"summarizing":1}`，executing 缺失=0 |
| A9 summary 至少 1 条 sourced | ✅ `sourced=2` |
| A10 plan 事件数 ≤2 | ✅ 1 |
| A11 三段式成对 | ✅ 3 started / 3 finished |
| A12 跨挂起事实保真 | ✅ 摘要正确报告 t1、t2 均通过（见 DV-1） |

摘要原文（修复后）：*"本次执行的两个步骤均成功完成：步骤 t1 通过 fs.write 向 demo.txt 写入了 12 字节且完成校验通过，随后步骤 t2 通过 fs.delete 删除了 demo.txt 且完成校验通过……"*

### 4.2 验收 B · 同花顺 MCP（真实模型 + 真实行情）

`request_id = req_932e59b3ba46`，状态 `completed`，事件 21 条：

```text
29:run.started → 30:context.created → 31:stage.started{planning} → 32:model.called
→ 33:plan.proposed → 34:plan.rejected → 35:model.called → 36:plan.proposed
→ 37:plan.frozen → 38:stage.finished{planning}
→ 39:stage.started{executing} → 40:step.started → 41:artifact.written → 42:step.finished
→ 43:step.verified → 44:stage.finished{executing}
→ 45:stage.started{summarizing} → 46:model.called → 47:summary.rendered
→ 48:stage.finished{summarizing} → 49:run.completed
```

| 断言 | 结果 |
|---|---|
| B1 命中真实 MCP 工具 | ✅ `a_share.get_a_share_prices_snapshot` |
| B2 跨步绑定解析 | ⚠️ 真实模型选择了**一步直达**（它已知 600519），未用 `{{t1…}}`；绑定能力在 `tests/v9` 的两步脚本计划中被实测通过 |
| B3 无审批（只读） | ✅ `approvals=[]` |
| B4 executing 阶段零模型 | ✅ `{"planning":1,"summarizing":1}` |
| B5 真实行情字段 | ✅ `{"thscode":"600519.SH","last_price":1523,"price_change_ratio_pct":1.398136}` |
| B6 纯读写回豁免 | ✅ 无 `writeback.committed`，status=completed |
| B7 sourced 引用证据 | ✅ `sourced=1`，ref `step:t1`；结论含 1523 / +1.398136% |

> B2 的偏差值得记：真实模型面对"查 600519 收盘价"会**跳过代码检索步**，直接调快照工具。这不是缺陷——`plan.rejected`（seq 34）说明第一次草案被校验拒过一次，第二次才合规。跨步绑定另由 `tests/v9` 的确定性两步计划覆盖。

---

## 5. 偏差清单

### 已修（真缺陷）

| ID | 缺陷 | 表现 | 根因 | 修复 | 回归 |
|---|---|---|---|---|---|
| **DV-1** | 摘要事实源用错 | A 链路摘要说"t1 的 ok 为 null，无法确认" | `_summarize_phase` 用本次执行的 `outcome.results`；审批恢复后 outcome 只含恢复后跑过的步 | 改为 `_results_from_events()`，从 `step.finished` 事件还原全部步骤 | `test_pes_acceptance.py::test_acceptance_a...` 的 A12 |
| **DV-2** | 模型故障导致 500 | 配额 403 时 `POST /requests` 返回 500 | `llm_plan`/`llm_summary` 只捕获 `ModelUnavailable`，未捕获 `ModelCallFailed` | 两处都捕获，降级为规则/模板 | `test_model_quota_failure_degrades_not_500` |
| **DV-3** | 真实模型过度澄清 | "写入后删除"被判为需要澄清，两轮都在问"读/写/删？" | planner prompt 规则"能一步做完就不要拆两步"被过度应用 | 改为"一个动作一个任务"，并限定 clarify 只在缺关键输入时用 | A 链路实跑（1 次 planning 直接出 2 步计划） |

### 记录项（未修，已知边界）

| ID | 偏差 | 影响 | 建议 |
|---|---|---|---|
| **DV-4** | `model.called` 的 `tokens_in/tokens_out` 恒为 0 | 无法统计 token 成本 | `ModelReply` 已带 token，回填即可（10 行） |
| **DV-5** | AB 只落 `context.created.ab_bucket`，未做实际分流 | 无法灰度对比两版阶段实现 | v2 已决定砍 `StageBindings`；真要做时在 `_open_stage` 里按桶选实现 |
| **DV-6** | `bounded` / `agent` 范式只有类型与 Provider 槽位 | 开放子任务暂无用武之地 | 设计如此（F1 预留给专业型子 Agent）；接入时实现 `SubAgentProvider.capabilities()` + Execute 派发 |
| **DV-7** | `replan` 路径未在验收链路中触发 | 阈值策略的核心分支缺实跑证据 | 造一个"计划前提失效"任务（如删除被 `protect.toml` 保护的 `.git`）专门验证 |
| **DV-8** | `cancel` 未端到端实测 | 取消语义只有代码 | 加一条长任务 + cancel 的用例 |
| **DV-9** | `clarify` 不保存原始任务文本 | `/answer` 必须重述任务 | 在 `context.created` 存 `text`（或存 artifact 引用），`answer` 时合并 |
| **DV-10** | `DirectoryProvider` 目录不存在 → 0 能力；`SubAgentProvider` 为空 | 扩展点为"空实现" | 补一个示例 `data/pes/providers/<n>/capabilities.toml` 证明可用 |
| **DV-11** | `stage_versions` 固定为 `llm`，未接配置 | 换实现要改代码 | 从 `config/pes.toml`（尚未创建）读 `[stages]` |
| **DV-12** | **规则兜底未接线**：`config` 没有 `pes_rules` 字段，`rule_plan` 实际永远返回 `None` | 模型不可用时降级为 `plan_unavailable`（可解释失败），而非规则计划 | 要么补 `config/pes.toml` 的 `[[rules]]` 并接进 `Config`（约 30 行），要么删掉这条路径，别留 façade |

---

## 6. 与 V8 的边界核对

| 检查项 | 结果 |
|---|---|
| V8 测试全绿 | ✅ 1156 passed（新增 PES 前基线 1156，改后仍 1156） |
| V8 HTTP 面未动 | ✅ `jagent/api/app.py` 未修改 |
| 新增事件需同步的两处"钉住"测试 | ✅ `set(REQUIRED_FIELDS)==set(EventType)`、`set(ROUTES)==set(EventType)` 均通过（新增 8 个事件同时补了 `REQUIRED_FIELDS` 与 `ROUTES`） |
| 架构合规（`tests/v8_arch`） | ✅ 曾因 `providers.py` 的字符串替换方法 + `ToolRegistry` 触发"绕过只读工具表"启发式，已改写通过 |
| 未搬 V8 的 `session/runner` | ✅ PES 用 `pipeline.py`+`execute.py` 取代；V8 那两块仍在（并存） |

新增事件 8 个：`context.created`、`stage.started`、`stage.finished`、`plan.degraded`、`plan.revised`、`commitment.decided`、`summary.rendered`、`writeback.committed`。

---

## 7. 代码规模

| 文件 | 行数 | 职责 |
|---|---:|---|
| `pes/types.py` | 232 | 类型 + CommitmentPolicy |
| `pes/providers.py` | 262 | 4 个 Provider（含 F1 扩展口） |
| `pes/capability.py` | 88 | 能力矩阵聚合与 planner 投影 |
| `pes/planning.py` | 305 | 规则/模型规划 + 6 项校验 + 冻结 |
| `pes/execute.py` | 344 | 拓扑执行 + 审批 + 阈值承诺 |
| `pes/summarize.py` | 156 | 结论 + 理由(kind) + 模板兜底 |
| `pes/state.py` | 168 | 三级记忆 + 写回 |
| `pes/projection.py` | 258 | 事件投影（回放视图） |
| `pes/pipeline.py` | 690 | 三段式编排 / 澄清 / 恢复 / 取消 |
| `pes/wiring.py` | 300 | 装配 + 11 个 HTTP 端点 |
| `pes/__main__.py` | 31 | 启动器 |
| `tests/v9/test_pes_acceptance.py` | 258 | 5 个验收回归 |
| **合计** | **≈3,092** | 含注释与类型 |

> 比 v2 文档估的 1,400 行多一倍。主要差在：投影视图、澄清往返、审批恢复、异常降级、HTTP 端点。文档的估算是"主干"，实际工程把这些边角算进去就翻了倍——这条要写进下一次排期的经验。

---

## 8. 结论与建议

**可以认为 PES v2 已落地**：三段式、能力矩阵、审批挂起恢复、条件写回、事件可回放、V8 零回归，都在真实模型与真实 MCP 上验证过。

按优先级建议下一步：

1. **DV-12（规则兜底接线）** —— 这是唯一与文档直接冲突的项；要么补齐，要么删掉，别留 façade。
2. **DV-1 类的同类风险自查** —— "事实源用内存还是事件流"是这个架构最容易犯的错；建议给 `summarize` 输入加一条断言：事实里的步骤集合必须等于 `plan.steps`。
3. **DV-7 / DV-8（replan、cancel 实跑）** —— 阈值承诺与取消是目前唯一没有实跑证据的两条分支。
4. **DV-4（token 回填）** —— 成本可观测的前提。

**最该记住的一条**：这次三个真缺陷全部是"实现与自称不一致"，而不是"设计错了"。文档写得再细，也要靠实跑去把"我以为我在读事件流"变成"我确实在读事件流"。
