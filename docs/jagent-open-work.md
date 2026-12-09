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

## 八、运行时实验发现（2026-12-09，真跑后端得到）

> 不是读代码猜的：全部用运行中的实例跑出来，附事件/响应证据。

| # | 发现 | 证据 | 性质 |
|---|---|---|---|
| **E1** | **热重载丢凭据** | 写一个能力包 + 切换任一环境后，MCP 全部报 `Missing X-api-key`；`environments.servers()` 没回落 `.env` 共享 key | **已修**（`servers()` 统一回落，`build_pes` 复用） |
| **E2** | **取消会弄脏事件流** | 规划中取消 → 事件序列 `run.cancelled → model.called → plan.frozen → stage.started(executing) → run.transition_rejected("run is already cancelled")`；且 `/requests/{id}` 报 **status=running**、`plan_version=1` | **未修，最严重** |
| **E3** | **终态被后续事件覆盖** | 同上：`projection` 的 `plan.frozen` 分支把 `status` 重置回 `running`，没有"终态粘滞"守卫 | 未修（~3 行） |
| **E4** | **REPAIR 实际不可达** | 单步失败 `damage=1.0`；双步失败在 t2 `damage=0.5`；阈值 0.3 → 恒 `replan`。REPAIR 需 ≥4 步且失败在末端 | 设计缺陷 |
| **E5** | **跨步绑定整链失败** | 能力 `data` 字段 schema 是 `{}`（不透明）→ 模型猜 `data.items.0.thscode`，真实返回 `data.item`；`binding failed: ... available: item, timestamp`；replan 再猜 `items[0]` 仍错 | 机制缺口 |
| **E6** | **未知路径回落 SPA** | `GET /requests/{id}/artifacts/x` 返回 **200 text/html**（被 `/{full_path}` 接走），不是 404 | 小 bug |
| **E7** | 三个已知缺口被运行时确认 | `/sessions/{sid}/memory` → `{}`；`model.called` tokens `(0,0)`；`step.finished` 无 `duration_ms`；`budget.consumed` 0 条 | 对应 H1/H2/S2/S3 |

### 由实验提出的新功能（建议排期）

| # | 功能 | 做法 | 量 | 价值 |
|---|---|---|---|---|
| **N1** | 取消协作化 | 新增非终态 `cancel.requested`；pipeline 在**每个阶段边界**检查并自行收口；`cancel` 幂等 | ~30 行 | 关掉 E2 |
| **N2** | 终态粘滞 | `projection` 在 `view.terminal` 后忽略任何状态变更 | ~3 行 | 关掉 E3 |
| **N3** | 观测样本喂给 planner | 每工具缓存最近一次成功返回的 **keys 树**（如 `data.item[].thscode`），注入能力描述 | ~40 行 | 关掉 E5；让"能力会自我描述" |
| **N4** | 绑定容错 | 路径失败时深度搜索同名键（`item`/`items` 归一化），再报错 | ~20 行 | 同上，兜底 |
| **N5** | 损伤模型修正 | `damage` 只算**下游**步，或阈值按计划形状可配 | ~10 行 | 关掉 E4；让 REPAIR 可达 |
| **N6** | `/api/*` 未命中 404 | SPA 回落只接受非 `/api/`、非 `/requests/`、非 `/capabilities` 前缀 | ~5 行 | 关掉 E6；前端拼错立刻暴露 |
| **N7** | 能力包热加载入口 | `POST /admin/reload`（或文件监听），现在只能靠切换环境触发 | ~10 行 | 加能力包不用重启也不用动环境 |
| **N8** | 裁决带计划版本 | `commitment.decided` 加 `plan_version`；控制面按版本分组 | ~5 行 | 两次失败不再看起来像重复 |

### 实验结论

- **取消是当前最薄弱的一环**：语义是"直接写终态"，而执行体不会停下来，两者一起把事件流写脏了；`run.transition_rejected` 说明终态守卫在起作用，但只保住"不再写终态"，没保住"不再写别的"。
- **跨步绑定的失败不是模型笨**：`data` 在能力描述里是不透明对象，模型只能猜；修 schema/样本比改提示词有效。
- **阈值策略在短计划上退化成"总是重写计划"**：2 步以内失败必 replan，REPAIR 基本用不上。
