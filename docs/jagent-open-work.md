# 未完成清单（唯一待办）

> 本文件是**唯一的待办来源**。之前分散在 `feature-inventory` / `small-wins` / `ui-copy-proposal` 三份的内容已合到这里，那三份已删除。
> 口径：按**代码**判断，路由在 ≠ 功能通。
> 完成定义：代码 + 测试 + 文档一行 + 提交，缺一不算完成。

---

## 一、后端半成品（接口在、功能没闭环）

| # | 项 | 现状证据 | 该做什么 | 量 |
|---|---|---|---|---|
| **H1** | 记忆只读不写 | `session_put`/`shared_put` 定义后**零调用**；`_memory_digest` 永远读空表 | `_summarize_phase` 末尾写 `last_conclusion` | ~15 行 |
| **H2** | 预算不生效 | `BUDGET_CONSUMED` 从不 emit；`budget.exhausted` 全仓 0 处；`max_wall_s` 只校验类型 | 每步 emit + 超限 `failed{budget_exhausted}` | ~20 行 |
| **H3** | 规则快路径空转 | `rule_plan` 读 `config.pes_rules`，`Config` 无此字段 → 恒 `None` | 加 `pes_rules.toml` + Config 字段；或删掉该路径 | ~30 行 + 1 TOML |
| **H4** | 审批指纹不对账 | `payload_hash` 已记录、`fold` 存了 `approved_hash`，`decide` **从不比对** | 恢复前比对，不一致拒恢复 | ~10 行 |
| **H5** | 范式分派没实现 | `execute` 只跑 flow；`bounded`/`agent` 只在类型与 Provider 里 | 实现 `bounded` 有界内循环，或删枚举 | 中 |

## 二、实现了但没验收

| # | 项 | 现状 | 动作 |
|---|---|---|---|
| V1 | `replan` 路径 | 代码可达，两条验收链路都没触发 | 造一个"计划前提失效"任务（如删除被 protect 保护的文件） |
| V2 | `cancel` | 代码可达，无测试 | 加一条长任务 + cancel |
| V3 | `kv/*` 写回分支 | 白名单支持，pipeline 只发 `content_status` | 要么用起来，要么收窄白名单 |
| V4 | 技能 | 路由返回空形状，页面是"规划中" | 等"技能 = 能力预设组合"的定义 |
| V5 | 产物读取 | `ArtifactStore.get_bytes` 只有内部调用 | 加 `GET /requests/{id}/artifacts/{aid}`（~20 行） |
| V6 | 前端 4 个死声明 | `/api/runs/{id}/events`、`/timeline`、`/api/flow/topology`、`/api/metrics/session` 后端没有、前端也没调用过 | 从 client 删掉 |

## 三、前端待接线 / 文案遗留

| # | 项 | 现状 | 动作 |
|---|---|---|---|
| F1 | 原始事件查看器 | 后端 `/requests/{id}/events` 已有，前端无入口 | 加"事件"页签（纯前端） |
| F2 | planner 视图 | 后端 `/capabilities?view=planner` 已有，前端无入口 | 做"模型视角"页（纯前端） |
| F3 | 被拒原因展开 | `control.plan_rejections` 只有计数 | 点击展开校验错误（纯前端） |
| F4 | 写回内容 | `/requests/{id}/writeback` 已有，前端只显示 digest | 加查看（纯前端） |
| F5 | 记忆查看 | `/sessions/{id}/memory` 已有，但 H1 导致恒空 | 等 H1 后加页 |
| F6 | 环境表单残留 | 已隐藏 Headers/TLS，但 `state` 仍带着并随请求发送 | 从 state 与请求体真正删掉 |
| F7 | 技能页 | 已改成"规划中"说明页 | 随 V4 |

## 四、可选小扩展（地基已有、只差接线）

| # | 项 | 已有部分 | 打通什么 | 量 |
|---|---|---|---|---|
| **S1** | 外置能力包示例 | `DirectoryProvider` 已实现，`data/pes/providers/` 是空的 | 用户加能力不写 Python；可复制模板 | **0 行**（1 个 TOML） |
| **S2** | token 真实化 | `ModelReply` 已解析 tokens，`pipeline.py:560` 写死 0 | 成本可见；模型对比 | ~25 行 |
| **S3** | 每步耗时进事件 | `executor.py:340` 已算 `duration_ms`，只打日志没进 payload | 慢步定位 | **~3 行** |
| S4 | 能力级 timeout | `Capability.timeout_s` 定义但从未消费（假旋钮） | 单能力超时 | ~5 行 |
| S5 | 预算/成本展示 | 依赖 S2 + H2 | 运行详情显示花费 | 纯前端 |

**建议先做 S3 → S2 → S1**（合计 ~28 行 + 1 文件），一次提交补齐控制面与成本可见。

## 五、历史包袱清理（与功能无关，另开一刀）

| 级别 | 内容 | 量 |
|---|---|---|
| A | `contracts.py` 里 16 个零引用 dataclass（`Advice`/`EvidenceBundle`/`IntentDecision`/`Slot`/`Question`/`Delivery`/`RunVerdict`/`StepReport`…） | ~200 行 |
| A | `compat.empty_domain()` 只剩 skills 用 → 内联 | ~20 行 |
| B | 14 个无生产者事件 + `fold` 的 14 个 handler + `writer._expand_amended/step_to` + `statemachine` 的 stale 支路（**必须同批**） | ~180 行 |

## 六、建议顺序

```text
第 1 批（小、零风险）：S3 每步耗时 → S2 token → S1 能力包示例
第 2 批（安全 + 可控）：H4 审批对账 → H2 预算
第 3 批（连续性）：H1 记忆写入 → F5 记忆页
第 4 批（省钱）：H3 规则快路径
第 5 批（清理）：A 级 → B 级（单独提交，跑全套验收）
待定：H5 bounded、V4 技能（需要先定概念）
```

## 七、不要做

- 为了"看起来完整"加 A/B、多租户、知识库 Kernel（用户不多，全是抽象）；
- 先做 UI 再做能力（测试平台就是这么活了 1 天、删了 10,613 行）；
- 把 `compat.py` 当内核改（它只是前端契约）。

## 八、Bug 清单（真跑后端得到，含已修）

> 全部有复现路径与证据，不是读代码猜的。
> 严重度：**P0** = 数据/安全/核心链路；**P1** = 功能名不副实；**P2** = 显示/可观测。

| ID | 严重度 | 现象 | 复现 | 位置 | 状态 |
|---|---|---|---|---|---|
| **B1** | P0 | 任一环境启停后，全部 MCP 工具报 `Missing X-api-key`（热重载丢了 `.env` 共享 key），直到重启 | 写能力包 → `POST /api/environments/deactivate` → 跑一次 MCP 任务 | `environments.servers()` / `wiring.reload()` | ✅ 已修 `078f083` |
| **B2** | **P0** | **取消不协作**：规划中取消后仍继续 `model.called → plan.frozen → stage.started(executing)`，事件流被写脏 | 起一个长任务，规划中 `POST /requests/{id}/cancel`，看事件序列 | `pipeline.cancel` + `execute` 只在执行循环里查取消 | ❌ 未修 |
| **B3** | P1 | 终态被后续事件覆盖：取消后 `plan.frozen` 把 `status` 重置回 `running`，界面显示"已取消的运行正在运行" | 同上，查 `/requests/{id}` 的 `status` | `projection.project` 无终态守卫 | ✅ 已修 本次提交 |
| **B4** | P2 | API 前缀未命中回落 SPA：`GET /requests/{id}/artifacts/x` 返回 **200 text/html** | `curl -i /api/nope` | `wiring` 的 `/{full_path}` catch-all | ✅ 已修 本次提交 |
| **B5** | **P0** | **跨步绑定整链失败**：能力 `data` 字段 schema 是 `{}`（不透明），模型只能猜嵌套路径；猜 `data.items` 而真实是 `data.item` | 说"先查代码再用代码查价" | `providers` 的 output_schema + `executor._bind_value` | ❌ 未修 |
| **B6** | P1 | **REPAIR 不可达**：`damage` 把自身算进去 → 单步失败恒 `1.0`、双步失败在末端 `0.5`，阈值 `0.3` → 永远 `replan` | 任何 ≤3 步的计划失败一次 | `CommitmentPolicy` + `execute._decide` | ❌ 未修 |
| **B7** | P1 | 记忆恒空：`session_put`/`shared_put` 零调用 | `curl /sessions/<sid>/memory` → `{}` | `pipeline._summarize_phase` | ❌ 未修（=H1） |
| **B8** | P2 | token 恒 0：适配器解析了 usage，pipeline 写死 0 | `model.called` 事件 `tokens_in/out` 都是 0 | `pipeline._model_called` | ❌ 未修（=S2） |
| **B9** | P2 | 步骤耗时缺失：算了 `duration_ms` 但没进事件 | `step.finished` payload 无 `duration_ms` | `harness/executor.py` | ❌ 未修（=S3） |
| **B10** | P1 | 预算从不生效：无 `budget.consumed`、无 `max_wall_s` 校验 | 跑超时任务不会自行中止 | `pipeline._execute` | ❌ 未修（=H2） |
| **B11** | P2 | 两次失败看起来完全相同：`commitment.decided` 不带 `plan_version` | 一次 replan 后两次裁决行一模一样 | `contracts` 事件字段 | ❌ 未修 |

### 由 Bug 推导的功能（N1–N8）

| # | 功能 | 修哪个 Bug | 量 | 说明 |
|---|---|---|---|---|
| **N1** | 取消协作化：`cancel.requested`（非终态）+ 阶段边界检查 + 幂等 | B2 | ~30 行 | 没有它，取消永远会跑完并写脏事件 |
| **N2** | 终态粘滞 | B3 | ~3 行 | ✅ 本次已做（含回归） |
| **N3** | 观测样本喂 planner：缓存每工具成功返回的 keys 树注入能力描述 | B5 | ~40 行 | 最有产品价值：让跨步绑定"一次成" |
| **N4** | 绑定容错：路径失败时深度搜同名键（`item`/`items`） | B5 | ~20 行 | N3 的兜底 |
| **N5** | 损伤模型修正：`damage` 只算下游，或阈值按计划形状可配 | B6 | ~10 行 | 让 REPAIR 真正可达 |
| **N6** | API 未命中 404 | B4 | ~5 行 | ✅ 本次已做（含回归） |
| **N7** | 能力包热加载入口 `POST /admin/reload` | B1 相关 | ~10 行 | 现在只能靠切换环境触发 reload |
| **N8** | 裁决带 `plan_version` | B11 | ~5 行 | 两次失败不再像重复 |

### 实验结论

- **取消是当前最薄弱的一环**：语义是"直接写终态"，而执行体不会停，两者一起把事件流写脏；`run.transition_rejected` 说明终态守卫在起作用，但只保住"不再写终态"，没保住"不再写别的"。
- **跨步绑定的失败不是模型笨**：`data` 在不透明对象里，模型只能猜；修 schema/给样本比改提示词有效。
- **阈值策略在短计划上退化成"总是重写计划"**：2 步以内失败必 replan，REPAIR 基本用不上。
