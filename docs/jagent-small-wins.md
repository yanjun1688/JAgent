# 小而可发展：10 个改动 ≤ 一次提交、但能打开一条路的功能

> 判定标准：**改动小**（≤80 行或纯配置/纯前端）**且可发展**（改完不是孤立的打磨，而是把一条后续路径打开）。
> 取材原则：只挑**代码里已经存在、但没被用起来**的东西——这类改动的成本最低，因为地基已经付过钱了。
> 现状依据：`docs/jagent-feature-inventory.md`（H1–H5 为半成品，V1–V6 为未验收）。

---

## 总表（按性价比排序）

| # | 功能 | 改动量 | 已经存在的部分 | 打通什么 |
|---|---|---|---|---|
| **S1** | **外置能力包示例** | **0 行代码**（加 1 个 TOML） | `DirectoryProvider` 已实现，`data/pes/providers/` 现在是空的 | 用户加能力不用写 Python；能力矩阵可版本化 |
| **S2** | **token 真实化 → 成本可见** | ~25 行 | `ModelReply` 已解析 `tokens_in/out`，但 `pipeline.py:560` 写死 0 | 成本/阶段费用；模型对比；"这次花了多少" |
| **S3** | **每步耗时进事件** | **~3 行** | `executor.py:340` 已算出 `duration_ms`，**只打了日志没进事件** | 步骤级慢点定位；控制面补全 |
| **S4** | **审批指纹对账** | ~10 行 | `payload_hash` 已记录、`fold` 已存 `approved_hash`，**恢复时没比对** | 安全闭环（H4） |
| **S5** | **规则快路径接通** | ~30 行 + 1 TOML | `rule_plan` 已实现，只缺 `Config.pes_rules` | 简单任务 **0 次模型**（省钱/降延迟）+ 模型故障兜底 |
| **S6** | **记忆写入** | ~15 行 | `session_put`/`shared_put` 已实现，零调用（H1） | 多轮连续性；记忆页有内容 |
| **S7** | **预算 emit + 中止** | ~20 行 | `Budget`/事件/fold/projection 全在，只是不发（H2） | 可控性；预算可见 |
| **S8** | **产物内容端点** | ~20 行 | `ArtifactStore.get_bytes` 已实现，无 HTTP 通道 | 看工具原始输出（现在只能看截断观测） |
| **S9** | **原始事件查看器** | 纯前端 | `GET /requests/{id}/events` 已有 | 调试/审计；出问题能自己看 |
| **S10** | **planner 视图 + 被拒原因展开** | 纯前端 | `/capabilities?view=planner`、`control.plan_rejections` 已有 | 解释"模型看到什么""为什么被拒" |

---

## 一档 · 零代码（只加文件）

### S1 外置能力包示例（`data/pes/providers/<name>/capabilities.toml`）

**现状**：`DirectoryProvider` 会扫这个目录，但目录不存在 → 永远 0 个能力。格式在 `providers.py` 的 docstring 里写好了，就是没人写过一份。

**做什么**：加一个真实例子，比如"同花顺涨停复盘"——把 `a_share` 的两个工具组合成一个能力：

```toml
[[capability]]
name = "limit_up_review"
when_to_use = "复盘当日涨停梯队：先取涨停池，再取连板梯队"
tools = ["a_share.get_a_share_special_data_limit_up_pool"]
paradigm = "flow"
side_effect = "none"

[capability.input_schema]
type = "object"
properties = { trade_date = { type = "string" } }
```

**打通什么**：
- 证明"加能力不改代码"这条扩展口**真的能用**（否则它只是一句注释）；
- 给用户一个可复制的模板 → 后续"能力包版本化 / 按 profile 分组"有了起点；
- 能力清单页立刻多一章，Planning 多一个可选能力。

**成本**：一个文件，零编译风险。

---

## 二档 · 10–30 行

### S2 token 真实化（成本可见）

**现状**：适配器把 `prompt_tokens`/`completion_tokens` 解析进 `ModelReply`（`model.py:221-222`），但 `pipeline._model_called` 两行写死 0（`pipeline.py:560-561`）。**成本数据被丢掉**。

**做什么**：让 `llm_plan` / `llm_summary` 把 usage 带回来（加一个可选的 `on_call(usage)` 回调，或返回 `(result, usage)`），`_model_called` 填真实值。

**打通什么**：
- 控制面加"tokens 计划 / 收口"→ 一次请求的成本可读；
- 有了 token 才能谈"换小模型 / 压缩 prompt / 规则快路径省了多少钱"；
- `/api/runs` 列表可以按成本排序，做模型对比。

**注意**：`ModelReply` 已经有字段，不用改适配器。

### S3 每步耗时进事件（3 行）

**现状**：`executor.run_step` 算了 `duration_ms`（`executor.py:340`），只写进日志（`:367`），**没进 `step.finished` 的 payload**。

**做什么**：`step.finished` 加 `"duration_ms": duration_ms`；`projection` 读到 `StepView.duration_ms`；运行台步骤表加一列。

**打通什么**：一眼看出哪一步慢（MCP 调用 vs 本地 fs）；后续"每步超时/重试预算"有依据。

### S4 审批指纹对账（安全）

**现状**：`approval.requested` 记了 `payload_hash`，`fold` 存进 `step.approved_hash`，但 `pipeline.decide` 恢复时**从不比对**。

**做什么**：`decide` 里算 `digest_of(step.args)`，与 `approved_hash` 不一致就拒绝恢复并落 `approval.resolved{applied:false, reason:payload_mismatch}`。

**打通什么**：H4 关闭；"挂起期间计划被改"这条攻击面消掉。

### S5 规则快路径接通（省钱）

**现状**：`rule_plan` 实现了（关键词 → 单能力），但它读 `config.pes_rules`，`Config` **没这个字段** → 永远拿不到规则。

**做什么**：`config/pes_rules.toml` + `Config.pes_rules` + 在 `_planning_phase` 里优先尝试（调用已经在了）。规则支持 `args` 模板即可。

**打通什么**：
- "列出目录""读某个文件"这类任务**完全不调模型**（延迟从 30s 降到 1s、成本 0）；
- 模型故障时从 `plan_unavailable` 变成"降级执行"；
- 后续可以扩成"按 profile 的固定流程"。

### S6 记忆写入（连续性）

**现状**：`session_put`/`shared_put` 实现完整，**零调用** → 记忆永远是空表（H1）。

**做什么**：`_summarize_phase` 末尾写一条 `session_put(session_id, {"last_conclusion": ..., "last_run": request_id})`。

**打通什么**：`_memory_digest` 有内容 → Planning 能带着上一轮结论；`/sessions/{id}/memory` 有值 → 记忆页可做；后续"跨请求共享状态"（`latest_for_target` 这个未用 helper 就是为它准备的）。

### S7 预算 emit + 中止（可控性）

**现状**：`Budget` 有 `max_steps`/`max_wall_s`；`budget.consumed` 事件、fold handler、projection 全在；但**从不 emit**，`max_wall_s` 从不校验（H2）。

**做什么**：`_execute` 每步 emit `budget.consumed{kind:"step",delta:1,total:n}`；超 `max_steps` 或 `max_wall_s` → `run.failed{budget_exhausted}`。

**打通什么**：长任务不会无限跑；预算在控制面可见；后续可以按 profile 设不同预算。

---

## 三档 · 20–80 行（小功能）

### S8 产物内容端点

`GET /requests/{id}/artifacts/{artifact_id}` 返回文本/JSON（`ArtifactStore.get_bytes` 已实现）。前端在步骤观测旁加"查看完整输出"。

**打通什么**：工具原始输出可查（现在只能看截断后的 observations）；后续"产物 diff / 下载"有基座。

### S9 原始事件查看器（纯前端）

后端 `GET /requests/{id}/events` 已返回完整事件流；前端加一个"事件"页签，表格 + 按 type 过滤。

**打通什么**：调试与审计自助；不用再拉日志。

### S10 planner 视图 + 被拒原因展开（纯前端）

- `GET /capabilities?view=planner` 返回**模型看到的那 4 个字段** → 做一个"模型视角"页；
- 控制面的 `plan_rejections` 展开校验错误 → 解释"为什么这份计划不合法"。

**打通什么**：能力选错时能定位是"描述没写清"还是"槽位没给全"；这是后续优化 Planning 的唯一反馈通道。

---

## 建议先做这三个（有依赖顺序）

```text
S3 每步耗时（3 行）      → 控制面立刻完整，零风险
S2 token 真实化（25 行）  → 成本可读，后续所有"省钱"讨论才有依据
S1 能力包示例（0 行）     → 证明扩展口可用，给用户模板
```

然后按 **S4（安全）→ S6（连续性）→ S5（省钱）** 推进；S7/S8 视是否要上生产再定；S9/S10 是纯前端，随时可做。

---

## 明确**不要**做（避免再绕一圈）

| 不要 | 原因 |
|---|---|
| 为了"看起来完整"加 A/B、多租户、知识库 Kernel | 用户不多，全是用不上的抽象（历史考古 §7 模式 5） |
| 重写 `fold.py` / `contracts.py` | 历史包袱清理（A/B 级）另开一刀，别和功能混在一起 |
| 把 `compat.py` 当内核改 | 它是前端契约；改它等于改前端约定 |
| 先做 UI 再做能力 | 上次这么干删了 10,613 行（测试平台活了 1 天） |

---

## 附 · 每条的验证方式

| # | 怎么证明做成了 |
|---|---|
| S1 | `curl /api/knowledge` 的 chapters 多一章；`/capabilities?view=planner` 多一项 |
| S2 | `/api/runs/{id}/console` 的 `control` 里 tokens 非 0；`model.called` 事件带真实 token |
| S3 | `step.finished` payload 有 `duration_ms`；运行台步骤表显示耗时 |
| S4 | 挂起后篡改 `plan.frozen` 的 args → 恢复被拒（`approval.resolved{applied:false}`） |
| S5 | 说"列出当前目录"→ `models_by_stage` 为空、`plan.degraded{reason:rule_fast_path}` |
| S6 | `curl /sessions/<sid>/memory` 有 `last_conclusion` |
| S7 | 跑一个超 `max_wall_s` 的任务 → `run.failed{reason:budget_exhausted}` |
| S8 | `curl /requests/<rid>/artifacts/<aid>` 返回内容 |
| S9/S10 | 页面能看到事件表格 / 模型视角 / 拒绝原因 |
