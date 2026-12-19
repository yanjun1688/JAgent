# JAgent PES v2 · 实施规格（通用型 + 可抽象化扩展口）

| 项 | 内容 |
|---|---|
| 版本 | v2.0（2026-12-09） |
| 状态 | **实施中** · 唯一编码依据 |
| 取代 | `jagent-pes-technical-architecture.md` v1.1 中与本文冲突的部分；红队修订已全部吸收 |
| 参照 | `jagent-pes-redteam.md`（为什么改）、`jagent-pes-technical-architecture.md` v1.1（未改动章节） |
| 基线 | HEAD `4d7c8a3`，`pytest tests -q` → 1156 passed / 47s |

---

## 0. 两个已定分叉

### F1 · 通用型 + 可抽象化扩展口

**决议**：MVP 做**通用型**（不锁领域），但能力来源做成 **Protocol**，专业型子 Agent 将来作为**一种 Provider** 插入，内核不改。

```python
# pes/providers/base.py —— 内核只认这个协议
class CapabilityProvider(Protocol):
    namespace: str                                  # 工具名前缀，如 "fs" / "meta" / "quant"
    def capabilities(self) -> Sequence[Capability]: ...
```

三层来源，MVP 只实现前两层：

| 层 | Provider | 范式 | MVP |
|---|---|---|---|
| 通用 | `LocalToolProvider` | `flow`（fs / shell / http） | ✅ 实现 |
| 外部 | `McpProvider` | `flow`（一个 MCP 服务 → 一组能力） | ✅ 实现 |
| 扩展 | `DirectoryProvider` | `flow`/`rules`（`data/pes/providers/<n>/` TOML） | ✅ 接口 + 最小实现 |
| **预留** | `SubAgentProvider` | **`agent`**（整个专业型子 Agent 作为一个能力） | ⬜ 只留协议位 |

**关键**：`paradigm` 枚举里保留 `"agent"`，`Capability` 结构预留 `entrypoint: str | None`。将来 `SubAgentProvider` 把"一个专业子 Agent"注册成一个能力，Planning 无从区分它和普通能力 —— **这就是口子**。

### F2 · 按切片实施

按 §6 的 S0–S6 顺序做，每片可独立验收。

---

## 1. 相对 v1.1 的八处修订（红队结论落地）

| # | 修订 | 从 | 到 |
|---|---|---|---|
| 1 | 失败处置 | 删 replan，失败即失败 | **CommitmentPolicy 阈值**：retry / repair / replan / abandon / escalate |
| 2 | 计划可变性 | 冻结后不可变（I1） | **有界修订**：≤`max_revisions`，`plan.revised` 落事件可回放 |
| 3 | 执行期模型 | I5 零模型调用 | **模型不参与调度**：允许 `bounded` 能力内部有界调用 |
| 4 | 能力抽象 | 通用 + 限 6 个 | **Provider 协议 + 分层**；`flow` 为主，`bounded`/`agent` 预留 |
| 5 | 模糊输入 | 无出口 | **Planning 双出口**：`plan` \| `clarify` |
| 6 | 状态隔离 | 声称无状态（AST 扫） | **每请求独立 fold 视图**（world 按 request 切片） |
| 7 | 契约 | 无快照 | **FrozenPlan 内嵌 capability_snapshot + tool_snapshot** |
| 8 | 阶段 AB / 写回 | StageBindings + 写回必达 | **砍 AB**（用 config_hash）；写回**条件必达** |

---

## 2. 组件与文件

```text
src/jagent/pes/
  __init__.py / __main__.py   # 包入口与 HTTP 服务启动（python -m jagent.pes）
  contracts.py / types.py     # 事件、ToolSpec、Budget、Capability、FrozenPlan 等核心契约
  ports.py / model.py         # ModelPort 协议与 OpenAI 兼容模型适配
  config.py / config/*.toml   # 外部化配置与指纹
  capability.py / providers.py# 能力矩阵与 Provider（Local / MCP / Directory / SubAgent）
  planning.py                 # 规则快路径 + LLM 规划 + 校验与冻结
  reference_path.py / reference_check.py  # 跨步引用解析与计划期校验
  commitment.py / execute.py  # 阈值承诺裁决与拓扑执行
  summarize.py                # 结论收口与模板兜底
  pipeline.py                 # 三段式编排根（唯一冻结/修订计划处）
  projection.py               # 只读事件投影（RequestView）
  state.py / environments.py  # SQLite 三级记忆与写回 / MCP 环境存储
  knowledge.py                # 能力清单文档视图
  compat.py / wiring.py       # FastAPI 装配与前端 ui-admin 兼容映射
  adapters/mcp.py             # MCP 外部工具适配
  harness/                    # 执行底座（store/writer/executor/verify/binding/sandbox/registry/artifacts/classify/contract_snapshot/observed_schemas/statemachine）
  subagents/coderunner/       # 临时沙箱长任务代码执行 SubAgent（feat/code-runner；形态 2 存档于 feat/coding-subagent）
```

**边界**：`pes/` 编排层调用 `harness/` 与 `adapters/`；`harness/` 与 `adapters/` 禁止反向依赖编排模块（由 `tests/v9/test_contracts_conformance.py` 机械守卫）。

---

## 3. 能力矩阵

```python
@dataclass(frozen=True)
class Capability:
    name: str                      # "fs_write" / "mcp__a_share__prices_snapshot"
    provider: str                  # "local" / "meta" / "a_share"
    description: str
    when_to_use: str               # 给 Planning 的唯一自然语言
    paradigm: str                  # "flow" | "bounded" | "agent" | "rules"
    tools: tuple[str, ...]         # registry 里的真实工具名（对 LLM 不可见）
    input_schema: dict
    output_schema: dict
    side_effect: str = "none"      # none | reversible | irreversible
    timeout_s: float = 30.0  # 已删除：从未被消费
    max_iterations: int = 1        # 仅 bounded
    entrypoint: str | None = None  # 仅 agent（预留）
```

**规划期投影**（LLM 只见四项）：`name` / `when_to_use` / `input_schema` / `output_schema`。

**MVP 能力清单**（由 Provider 生成，不是手写 6 个死名字）：

| 来源 | 生成的能力 |
|---|---|
| `LocalToolProvider` | `fs_read` `fs_list` `fs_write` `fs_delete` `shell_exec` `http_get` `http_post` |
| `McpProvider(meta)` | 2 个（`get_meta_tickers_search` / `get_meta_tickers_list`） |
| `McpProvider(a_share)` | 21 个（价格快照、历史、财报、涨停池、龙虎榜、集合竞价…） |

合计约 **30 个能力**。这直接证伪了 v1.1 的"MVP 限 6 个" —— 通用型必须让 Provider 批量生成能力，而不是手写。

---

## 4. Planning

```python
@dataclass(frozen=True)
class TaskDraft:
    key: str
    capability: str
    args: dict[str, Any] = field(default_factory=dict)
    depends_on: tuple[str, ...] = ()
    note: str = ""

@dataclass(frozen=True)
class PlanningResult:
    kind: str                          # "plan" | "clarify"
    plan: PlanDraft | None = None
    clarify: ClarifyRequest | None = None

@dataclass(frozen=True)
class FrozenPlan:
    draft: PlanDraft
    steps: tuple[Step, ...]
    capability_snapshot: dict[str, Capability]
    tool_snapshot: tuple[ToolSpec, ...]
    version: int                       # 1, 2, ...
    digest: str
    frozen_at: float
```

**决策顺序**（省调用是设计目标）：

```text
1. rule_planner 快路径：命中 config 规则 → 直接 PlanDraft（0 次模型）     ← 修 A11
2. 大目录（> tool_disclosure_threshold）先做一次轻量索引选择；Planner 只看核心 ∪ 候选的完整 schema
3. LLM planning：1 次 → PlanningResult（plan | clarify）
4. 校验不过 → plan.rejected + 重问（≤3 次）→ rule_planner → failed
5. ModelUnavailable → rule_planner + plan.degraded
```

**校验（6 项，确定性）**：能力存在且 enabled｜args 键 ⊆ input_schema.properties｜required 齐｜depends_on 存在且无环｜tasks ≤ max_steps｜key 唯一。

---

## 5. CommitmentPolicy（阈值承诺）

```python
@dataclass(frozen=True)
class CommitmentPolicy:
    repair_threshold: float = 0.30
    max_revisions: int = 1
    max_retries_transient: int = 2

    def decide(self, failure, plan) -> Decision: ...
```

```text
damage   = |失效下游步| / |总步|
parallel = 计划并行宽度（叶子层宽度，串行 = 1）
thr      = repair_threshold * min(2.0, parallel)     # 串行计划容忍度最低

瞬时        → RETRY（≤2 次）
确定性/权限  → ESCALATE（需审批）或 ABANDON
damage ≤ thr → REPAIR（只重跑本步+下游，plan.revised{kind:repair}）
damage > thr → REPLAN（version+1，≤max_revisions，plan.revised{kind:replan}）
超预算      → ABANDON
```

依据：全串行计划切 replan 的损伤阈值约为并行计划的 1/w（arXiv:2611.19663）。PES 的 PlanDraft 常是串行链 → 容忍度低 → 更容易触发 replan。**这正是修 v1.1 "永不 replan" 的地方。**

---

## 6. 切片

| 切片 | 内容 | 验收 |
|---|---|---|
| **S0** | `pes/` 包骨架；`context.py`；事件扩展（`context.created`/`stage.*`/`plan.revised`/`commitment.decided`/`summary.rendered`/`writeback.committed`）；fold 扩展 | 手写事件流 → fold 重建 → 断言 |
| **S1** | `Capability` + 3 个 Provider + 目录 + `/capabilities` | 列出 ~30 能力；planner 视图仅 4 字段 |
| **S2** | `planning.py` + `agent/planner.py` + `planner_rules.py` + 校验 + Clarify | 同输入 digest 稳定；规则命中 0 模型；clarify 可往返 |
| **S3** | `execute.py` + `commitment.py` + 审批 + 取消 + per-request world | 插入失败 → 决策事件；审批挂起 → 恢复续跑 |
| **S4** | `summarize.py` + `writeback.py`（条件） | 有副作用⇒必须 writeback；纯读豁免 |
| **S5** | `memory.py` + `api/pes_app.py` + 装配 + 启动 | 服务起、端点通 |
| **S6** | 两条验收链路 + 实跑日志 + 一致性审查 | 见 §7 |

---

## 7. 验收链路（自定 2 条）

### 验收 A · 本地写删链路（覆盖 写文件 + 删除走审批 + 挂起恢复 + 条件写回）

**输入**：`在 workspace 的 notes/demo.txt 写入 PES-ACCEPT-A，然后把 notes/demo.txt 删掉`

**必过断言**：

| # | 断言 | 覆盖 |
|---|---|---|
| A1 | 计划含 ≥2 步，且含 `fs.write` 与 `fs.delete` | Planning |
| A2 | `fs.write` 步**不产生** `approval.requested` | 免审批（reversible） |
| A3 | `fs.delete` 步**产生** `approval.requested` + `run.suspended` | 审批（irreversible） |
| A4 | 挂起时文件**存在**；`POST /requests/{id}/decision` 批准后恢复 | 挂起/恢复 |
| A5 | 恢复后 `fs.delete` 执行，终态文件**不存在** | 续跑 |
| A6 | `request.completed` 前有 `writeback.committed`（计划含 irreversible ⇒ 条件必达） | I6 |
| A7 | `stage="executing"` 期间 **0 条** `model.called` | I5 |
| A8 | `summary.rendered.sourced_count >= 1` | I9 |
| A9 | `plan.frozen` + `plan.revised` 总数 ≤ `max_revisions + 1` | I1 |

### 验收 B · 同花顺 MCP 多工具链路（覆盖 多工具 + 跨步绑定 + 只读免审批 + 纯读豁免）

**输入**：`用同花顺数据查 600519 最新交易日的收盘价`

**必过断言**：

| # | 断言 | 覆盖 |
|---|---|---|
| B1 | `plan.frozen` 的 capability 命中 `meta` / `a_share` 命名空间（真实 MCP 工具） | Provider |
| B2 | 计划含 ≥2 步，第二步 args 含 `{{t1.…}}` 绑定并被解析为第一步输出 | 跨步绑定 |
| B3 | 两步均**无** `approval.requested`（MCP 只读） | 免审批 |
| B4 | `stage="executing"` 期间 **0 条** `model.called` | I5 |
| B5 | 第二步 `step.verified` 的 observations 里有真实行情字段 | 真实数据 |
| B6 | 纯读任务 ⇒ `writeback` 可豁免，且**不判失败** | I6 条件化 |
| B7 | `summary` 的 sourced reason 引用第二步证据 | I9 |

---

## 8. 不变量 I1–I11

| ID | 不变量 | 判据 |
|---|---|---|
| I1 | 修订有界可回放 | `plan.*` 数 ≤ `max_revisions + 1`；每次 revision 记 `damage` + `invalidated[]` |
| I2 | 决策完备 | 每个失败 step 有 `commitment.decided`，取值合法 |
| I3 | 阶段有序 | `planning → executing → summarizing` 各一次成对（clarify 可往返） |
| I4 | world 隔离 | 请求 A 的 fold 视图不含请求 B 的键 |
| I5 | 模型不参与调度 | `executing` 阶段的 `model.called` 只能来自 `bounded` 能力内或 replan，且不产生 `plan.*` |
| I6 | 条件写回 | 计划含 `side_effect != none` ⇒ 必须有 `writeback.committed` |
| I7 | 能力白名单（快照） | `plan.frozen.capability_snapshot` 自洽于 `tool_snapshot` |
| I8 | 回放保真 | 重放两次逐字节相同，零模型 |
| I9 | 结论有源 | `sourced_count >= 1`，ref 指向已通过 step |
| I10 | 写回白名单 | `target ∈ {content_status, kv/*}` |
| I11 | 有界性 | `bounded` 内 `model.called` ≤ `max_iterations`；`revisions ≤ max_revisions` |

---

## 9. 清理演进记录

- V8 编排代码、历史归档与旧 `harness/fold.py` 双套投影均已移除；当前运行状态全部由 `projection.py`（只读投影）与 `harness/writer.py`（轻量 `run_id -> status` 终态守卫）承载。
- `tests/v9/` 为现行 PES 后端与 `CodeRunner` 子代理测试集（Wave 1–3 已全量接入）。

---

## 附录 · 实现修订（2026-12-12，Bug 修复批）

这一批修的是实现与规格的偏差，**不改变三段式与不变量**：

| 主题 | 规格补充 |
|---|---|
| 取消 | 新增非终态事件 `cancel.requested{reason}`；终态 `run.cancelled` 只能由执行体（关闭阶段后）或"无执行体时"的取消方写入。取消幂等。 |
| 承诺裁决 | 损伤深度 = **下游**受影响步数 / 总步数（不含自身）。`transient → retry`；`deterministic → replan`；`assertion → 浅损伤 repair（有上限）否则 replan`。`commitment.decided` 必填 `plan_version`。 |
| 跨步绑定 | 解析三段式：严格 → 容错（大小写/单复数/列表内唯一命中）→ 失败时列出可用键。观测结构样本可注入 Planning 作为提示（不是事实）。 |
| 预算 | 每次步骤执行 emit `budget.consumed{kind:"step",delta,total}`；执行循环检查 `max_wall_s`，超限以 `budget_exhausted: wall` 失败。 |
| 记忆 | 收口后写会话记忆 `last_conclusion`/`last_request`；记忆是派生缓存，不参与判定。 |
| 审批 | 恢复前比对 `payload_hash` 与当前计划该步的 `args` 摘要，不一致拒绝恢复。 |

---

> **实现修订（2026-12-12）**：`Capability.timeout_s` 从未被任何代码消费（执行期用的是
> `ToolSpec.timeout_s`），已从代码删除。本文中提及 `capability.timeout_s` / 单能力超时
> 的段落仅作历史设计参考；当前实现是 **`Budget.max_wall_s` 全局墙钟 + 工具级 `ToolSpec.timeout_s`**。

## 附录 · E5 渐进式工具披露（2026-12-19 实现）

**触发与配置**：`len(catalog) > Budget.tool_disclosure_threshold`（默认 50）才启用。默认
`tool_disclosure_max = 12`、`tool_disclosure_summary_chars = 160`；三者均在
`config/budget.toml` 落盘，缺失/非整数/越界在启动时 Fail-Closed。

**数据与投影**：

- `CapabilityCatalog.index_entries()` 只给 `name` + 原始 `when_to_use`，按 name 排序；渲染时逐条
  净化/截断后放 `capability_index` 不可信数据围栏。
- `planning.select_capabilities()` 用现有 `ModelPort.complete()` 调一次选择器，要求返回
  `{"kind":"select","names":[...]}`。服务端只收完整目录中精确存在的名字：去重、保序、截断。
  非 `select` / 非字符串数组 = 契约失败；合法但全是未知名字 = 合法空选择。
- 可见文集 = 核心能力（provider 为 `local` / `subagent` / `bounded`）∪ 合法选择 ∪ 调用方种子。
  Planner 只拿到 `CapabilityCatalog.subset()` 的完整 `planner_view()`；完整视图仍只有四字段。
- 选择是检索提示，不是权限：`check_draft`、引用校验、`freeze` 与 `plan.revised` 全用完整目录；
  `capability_snapshot` 仍只含实际使用的能力，不新增计划字段、不改 digest、不改事件词表。

**失败与状态**：

- 首次规划选择器失败/非法响应：该次尝试不调用 Planner；≤`max_plan_attempts` 次后走既有
  `rule_plan` 降级并显式失败。绝不回落全量 prompt。
- 合法空选择只暴露核心能力。被拒草案里点名的目录内合法能力并入下一次尝试；重规划并入当前计划
  用过的能力。重规划时选择器失败退回「核心 ∪ 旧计划能力」，仍不暴露全量。
- 选择调用在现有 `model.called` 上记 `purpose="tool_select"` 与真实 token；大目录的
  `model.called` 额外带 `disclosed` 名单供审计。无新事件类型、无新状态机。
- 小目录（≤阈值）路径零变化：单次 Planning 调用，不产生 `tool_select`，`model.called` 不带
  `disclosed`。披露不改变 I1–I11：选择只发生于 Planning（replan 属既有例外）。

## 附录 · E5 宏观多轮 Job（方案 B 一期，2026-12-19 实现）

**术语**：Job（外层目标，最多 `max_epochs` 个 Epoch）／Epoch（一次普通 PES Run）／Checkpoint（Epoch 完成后的确定性阶段成果快照）。

**数据**：Job 事件 `job.started / job.epoch_started / job.checkpoint / job.decided / job.finished` 只带 `job_id`（必填，**禁止 run_id**），`payload_job_id` 是唯一读法；`EventStore.read(job_id=...)`。Job 事件不经 Run 的终态守卫但被 `project_job()` 终态吸收；`JobView`、`JobEpochView`、`JobDecision` 见 `jobs.py`。

**有界状态机（`JobRunner`，同步单进程）**：

```text
job.started
  → epoch_started(e) → 普通 PesPipeline.handle（独立 run_id）
      → completed → job.checkpoint（从 Run 事件确定性生成）→ decider（独立 model.called job.decide）
          → job.decided(done)     → job.finished(completed)
          → job.decided(blocked)  → job.finished(blocked)
          → job.decided(continue) → e < max_epochs ? epoch_started(e+1) : job.finished(failed, max_epochs_exhausted)
      → failed/cancelled → job.finished(failed/cancelled)
```

- `max_epochs` 在 `budget.toml`（默认 3，硬上限）；JobSpec 只能调低不能超过。`max_epochs_exhausted` 不冒充完成。
- `build_checkpoint()` 只接受 completed Run：passed steps + verification + artifact refs + 有界观测摘录(600) + 模型总结(untrusted) + prior_digest；`digest=sha256(canonical body)` 串链。模型总结绝不当事实或指令。
- `format_checkpoint_context()` 12000 字符上限；`llm_plan` 的可选 `checkpoint_context` 经 `<checkpoint>` 数据围栏注入；决策器用 `<job_checkpoint>` 围栏；原始 `goal` 不变。`next_focus` 只作 untrusted hint。
- `parse_job_decision()` 仅认 `done/continue/blocked`：`done` 必须引用当前 Checkpoint 的真实 passed step 或 artifact；`continue` 必须有 `next_focus`；不合法/模型失败 → `job.finished(failed, invalid_job_decision)`，不续轮。
- `RequestSpec.context` / `RequestSpec.workspace_rel` 是内部可选输入，落 `context.created` 的两字段；workspace_rel 必须位于当前数据根内。Job 的 Epoch 全用 `jobs/<job_id>/ws` 和 `session_id=job:<job_id>`；单轮旧路径完全不变。
- 每个 Epoch 仍是普通 Run：I1–I11、审批、取消、预算、工具披露全部原样。`run.completed` 只结束 Epoch；只有 `job.finished` 结束 Job。Job 的 `done` 语义仍由模型判断，代码只保证有证据引用与硬性边界。
- 审批/澄清：`job.waiting_human` 由当前 Run 的 waiting_human/needs_input 推导，不重复落 Job 事件；决定/回答后恢复**同一 Epoch Run**，不新开轮。Epoch 边界可凭事件恢复；执行中进程崩溃不自动重放该 Epoch（一期不承诺）。
- 一期不做：后台异步执行/worker、SSE、并发 Job、并行 Epoch、累计 token 硬预算、层级子任务。

## 附录 · E5 长任务记忆（2026-12-19 实现，M1–M3）

**原则**：原始 EventStore / ArtifactStore 是唯一事实源；Job 记忆全部是派生视图，不建第二份真值。与用户
对话的通用 session memory 逻辑隔离。

**模块**（`src/jagent/pes/job_memory/`，按职责拆分）：

- `models.py`：不可变记录 `EvidenceRecord / ArtifactRecord / AttemptRecord / SideEffectRecord /
  DecisionRecord` 与 `TaskState`（epoch_cursor、last_checkpoint_digest、evidence、artifacts、attempts、
  side_effects、decisions、rollup_digests）。
- `state.py`：`build_task_state(JobView)` 纯投影；跨 Epoch 的步骤引用统一 `epoch:<n>/step:<id>`；
  同 artifact 去重；checkpoint 的 `side_effect` 决定是否进副作用账本。
- `context.py`：`assemble_context_pack(view, budget_chars, next_focus=...)` 确定性有界 Context Pack；
  顺序：最近决策/next_focus → 副作用 → 已验证证据索引 → 失败尝试 → 产物索引 → Rollup 历史 → 最新
  Checkpoint 细节；末尾 `clip` 到 `job_context_chars`。`retrieve_evidence(view, ref)` 按引用回查旧叶子。
- `rollup.py`：`unrolled_checkpoints()`、`rollup_candidates(view, after_epochs)`：未压缩叶子超过阈值时，
  除最新外全部成为候选。`build_rollup(view, checkpoints)` 只从旧叶子/决策生成确定性模板摘要，body
  `{level=1,covers_from,covers_to,source_digests,prior_rollup_digest,summary,citations,generated_by:"template"}`
  加 `digest=digest_of(body)`。`validate_rollup()` 校验 digest、连续完整覆盖、源 digest 存在、不覆盖
  已压缩源、citations 必须指向真实 passed step/artifact。Rollup 不调模型、不删旧事件。

**集成**：

- `build_checkpoint()` 约定扩展：每个通过步骤带 `capability` + `side_effect`（来自最后一次
  PLAN_FROZEN/PLAN_REVISED 的 capability_snapshot）；另存非 passed 的 `attempts`（step/tool/status/error_code）。
  这是 Additive 字段，旧 Checkpoint 缺失时按空/unknown 兼容。
- 新增 `job.rollup` EventType（必填 `job_id,rollup,rollup_digest`，不得带 run_id），`JobView.rollups`。
- `JobRunner._start_epoch`：下一 Epoch 前 `_maybe_rollup()`（`rollup_candidates` → build → validate →
  `job.rollup` → 重读 JobView），再 `assemble_context_pack`；`_ask_decider` 也用 Context Pack（围栏仍
  `job_checkpoint`）。`Rollup` 不产生模型调用，`model.calls` 数量不因压缩增加。
- `RequestSpec.use_session_memory`（默认 True）落 `context.created.use_session_memory=False`；Job Epoch
  传 False。`_memory_digest()` 对该 Run 返回空，`_summarize_phase()` 不写通用 `session_put`。普通
  单轮/对话记忆完全不变。Job 结束向对话回写最终结果未实现（显式留白，不做隐式灌入）。
- 新配置 `Budget.job_context_chars >= 1000`（默认 12000）、`job_rollup_after_epochs >= 1`（默认 3），
  来自 `budget.toml`，缺失/非法启动失败。
- `done` 证据引用接受 `step:<id>` 与 `epoch:<n>/step:<id>`（当前 Checkpoint n），兼容跨轮 TaskState 索引。

**验证**：`tests/v9/test_job_memory.py` 7 条 + `tests/v9/test_session_memory.py` 2 条：TaskState
聚合/去重/副作用/attempts，Context Pack 有界确定性且保留早期证据（含 60-Epoch 预算压力），按引用
回查/越界拒绝，Rollup 覆盖/链/digest 与篡改/缺源/坏引用/坏 prior 拒绝，真实 8-Epoch Job
（max_steps=1）自动生成 2 个 Rollup、旧事件全在、上下文 ≤5000、Job 作用域未写通用 session memory，
配置严格校验；session memory 的 upsert/命名空间隔离与真实 PES memory 围栏注入/跨 session 隔离。
全量 301 passed, 1 skipped；ruff/format/mypy/craftsmanship 通过（19 条 WARN，其中 1 条为 job_memory
长函数提示）。自检修正：Context Pack 超预算改为给最新 Checkpoint 细节与 Rollup 各预留固定比例配额，
避免线性增长的旧账本把当前细节整段挤掉；`validate_rollup` 校验 prior 链。真实 LLM 回归：此前 2-Epoch
真实任务在接入 TaskState 上下文后再次
`continue → done` 完成，FINAL.txt 内容正确，incoming_context 从 821→1569 字符（含新结构化账本）。

### E5 记忆补充：并发读锁、完整对话压缩与多级模型 Rollup（2026-12-19）

- `PesState` 以同一 `RLock` 保护所有读写（含 `conversation_get/put`）；并行读写由真实 8 线程测试覆盖。
- 对话压缩在独立模块 `pes/conversation_memory.py`，持久表 `conversation_memory` 与 `mem_session`/Job 记忆分离。
  `conversation_recent_turns` 最近原文；旧轮达到 `conversation_compact_after_turns` 或
  `conversation_compact_chars` 时调模型生成 `{summary,facts}`，`model.called{purpose:"conversation_compact"}`；
  非法/模型失败不更新旧记忆。`_memory_digest` 注入旧 key-value + Conversation Summary(untrusted) +
  Facts + Recent Conversation；Job 的 `use_session_memory=False` 同时跳过该读写。
- Rollup 增强：`build_rollup` 支持叶子与多级 sources；`build_llm_prompt/parse_llm_rollup` 模型摘要需提供
  本范围真实 citations，非法/不可用回退模板；`generated_by ∈ {template,llm}`。`rollup_group_candidates`
  仅合并**同 level** 顶层节点（满阈值进位），避免混合层无限升层，使顶层数量有界；`validate_rollup`
  校验 digest、level、源连续覆盖、source 未被其他 Rollup 重复消费、citations、`prior_rollup_digest` 链。
  Context Pack 的 Rollup 历史只列 `active_rollups` 顶层根。`job_runner._maybe_rollup` 循环叶子/同层合并，
  `_make_rollup` 记录 `model.called{purpose:"job.rollup"}`。原始叶子永不删除。

### 决策证据域与动作级累计证据（2026-12-19 后续）

- `jobs.DecisionEvidenceScope` 从已提交 Checkpoints 派生：`cumulative_refs` 含所有 passed step 的
  `epoch:n/step:id` 及 artifacts；`current_epoch_refs` 只含最新 Epoch（兼容裸 `step:id`）。
  `DecisionEvidenceScope.from_view` 同时服务 decider prompt 的语义与 `decision_is_valid`，避免域漂移。
  `DecisionRejection` 保留 `code`、`invalid_refs`、500 字内 `reply_excerpt`，由 JobRunner 写入
  `job.finished.decision_error`；非法决策终态 `invalid_job_decision` 不变。`done` 至少须引用一条当前证据。
- `build_checkpoint(..., redact_rules)` 的 passed step additive 字段 `args_excerpt`（300 字符，先 PII/secret
  脱敏，再逐值截断，按短标识优先排序，避免长 content 挤掉 path）与 `args_digest`（脱敏参数的规范 digest）。
  旧 Checkpoint 无字段时 `TaskState.EvidenceRecord` 默认空字符串，旧 digest 校验不受影响。
- `ContextPack [VERIFIED EVIDENCE INDEX]`、`format_checkpoint_context` 的 passed step 与 Rollup `_material`
  使用 `args_excerpt`；局部 Summary 在各处明确标注“仅本 Epoch，不是累计进度”。Rollup 的 LLM 规则要求以
  已验证 action/args/artifacts 为累计事实，单轮 summary 只能作为局部解读。旧 Rollup 的结构校验保持原样。

### P1 Summary 作用域、绑定参数证据与长任务 Eval（2026-12-19）

- `Summary.scope`（request/epoch_delta）成为第一条显式边界。`RequestSpec.summary_scope` 由 JobRunner
  设为 `epoch_delta`，并进入 context/summary/checkpoint。`llm_summary` 在 epoch_delta 用单独 system：
  只报告本轮，禁止对未在本轮出现的文件/阶段断言不存在；确定性 template 用“本轮”措辞。Decider 的
  system 明确局部 Summary 不能作为累计进度或完成依据。
- `pes/evidence.py` 是 Executor 与 Checkpoint 共用的唯一脱敏有界证据实现。Executor 已完成绑定/coercion
  后向 `STEP_FINISHED` additive 写 `bound_args_excerpt/digest`；Checkpoint `args_source` 明确 bound 优先、
  declared 旧事件回退；`effect_key` 仅作为工具中性的动作身份/去重指标。`STEP_STARTED` 不写完整 args，
  摘要先脱敏再截断，避免长 content 挤掉 path。
- Eval：长任务 `JobMemoryCase` 独立于 request `EvalCase`，复用 `EvalReport`/`EvalCaseResult.metrics`。
  离线 5 场景覆盖证据域、bound args/effect、Rollup、脱敏；在线入口允许真实模型但不作为离线通过依据。
