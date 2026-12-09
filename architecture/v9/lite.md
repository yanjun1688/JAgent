# JAgent V9-Lite · 实现架构

> **Status: 当前实现架构（S1 权威）。**
> 不是 [`target-state.md`](target-state.md) 的缩写版，而是**当前真正要写代码的那一版**。
> 入口：[`README.md`](README.md) · 决策：[`decisions.md`](decisions.md) · S1 任务：[`s1.md`](s1.md) · AI 规则：[`ai-playbook.md`](ai-playbook.md)

---

## 0. 一句话

> **薄 Harness Core（ReAct 单循环）+ `generic` profile + 可替换 Adapters。**
> 没有 plan-first，没有 API Test App，没有并行 V8。

```text
profiles/（S1 只有 generic；Phase 2 再加）
    │  system prompt + 工具子集 + 策略默认值
harness/
    ├─ Run / Iteration
    ├─ ReAct Loop
    ├─ Tool Gateway
    ├─ Context
    ├─ Sandbox
    ├─ Artifact
    ├─ Approval / Policy
    └─ Audit / Trace
    │ 依赖
adapters/
    ├─ Model
    ├─ Storage（SQLite / FS）
    ├─ Sandbox
    ├─ Knowledge（文件/外部）
    └─ Telemetry（可选）
```

依赖方向：

```text
api → harness → ports ← adapters
profiles → harness（只提供 prompt/工具子集，不写执行逻辑）
```

---

## 1. 目标与非目标

### 目标（S1）

1. 用 ReAct 单循环完成通用任务：会想、会调工具、会看结果、会停。
2. 工具走统一网关：注册、schema、策略、审批、脱敏、审计。
3. 有审批挂起/恢复；有取消与预算。
4. 事件可回放：零模型调用重建一次 run 的轨迹。
5. Harness 不认识任何业务：没有 pytest/OpenAPI/order 等领域词。
6. 有最小 eval：5 个通用任务，能判断"循环是否比模板/手工好"。

### 非目标（S1 禁止）

- 多租户/RBAC/RLS；只预留 `tenant_id`（默认 `"default"`）。
- 知识库 Kernel（chunk/embedding/ACL/图谱）。
- 多 Agent Coordinator；只留 `agent.spawn` 接口。
- 全事件溯源平台（projection/outbox）；事件库 + fold 足够。
- 自建 Eval 平台；复用 `evaluation` 投影。
- Artifact Review 工作流。
- V8 API/UI/事件兼容层、双写、双路径。
- App/Profile 平台（S1 只有 `generic` 一个 profile，不做多 Profile 抽象）。

---

## 2. Profile（原 App 概念）

**Profile 不是 UI、不是服务、不是产品页。** 它只是：

```text
Profile = system prompt + 工具子集 + 策略默认值（+ 可选输出模板）
```

| Profile | prompt 重点 | 工具子集 | 阶段 |
|---|---|---|---|
| `generic` | "按任务选工具；先看再做；不确定就问" | 全部 | **S1** |
| `coding` | "先读代码再改；改动后跑测试" | fs/shell/git/test | Phase 2 |
| `ops` | "先看状态再动手；写操作要审批" | http/shell/ssh | Phase 2 |

规则：

- S1 只有 `generic`；**没有 `profiles/api_test`，没有 `apps/` 目录**；
- 第二个真实场景出现、且 prompt/工具子集确实不同，才抽 Profile（`D-V9-019`）；
- Profile 不写执行逻辑，不绕过 Tool Gateway。

---

## 3. Harness Core

### 3.1 Run 生命周期

```python
@dataclass(frozen=True)
class RunSpec:
    intent: str
    profile: str = "generic"
    tenant_id: str = "default"
    budget: Budget = Budget()

class Harness:
    async def start(self, spec: RunSpec) -> RunHandle: ...
    async def resume(self, run_id: str, signal: Signal) -> RunHandle: ...
    async def cancel(self, run_id: str, reason: str) -> None: ...
```

状态：

```text
queued → running → waiting_human → running → completed
                 ↘ failed / cancelled
```

**`run.completed` 只表示循环结束，不等于任务成功。** 是否达成目标由使用方/评测判断；模型不签发结论（`D-V9-008`）。

持久化：

- **复用 V8 事件库**（SQLite append-only）+ `fold` 重建状态；
- Artifact 内容寻址落文件；
- 不做 projection/outbox 平台；查询直接 fold 或读投影缓存；
- 终态不可改写；拒绝/取消也落事件。

### 3.2 ReAct Loop（唯一执行模型）

```python
async def loop(ctx: RunContext) -> None:
    for n in range(ctx.budget.max_iterations):
        if ctx.cancelled or ctx.budget.exhausted:
            ctx.finish("failed", reason="max_iterations")
            return

        context = await ctx.context.build(ctx)          # profile prompt + task + recent + docs + tools
        reply = await ctx.model.call(
            messages=context.messages,
            tools=ctx.tools.descriptors(),
            response_format=ToolCallOrFinal,
        )
        ctx.audit.emit("model.called", reply.usage)

        if not reply.tool_calls:
            art = ctx.artifacts.create("final_answer", reply.text)
            ctx.finish("completed", artifact=art.id)
            return

        for call in reply.tool_calls:                   # S1 串行；并行是 Phase 2
            result = await ctx.tools.execute(call)
            if result.pending_approval:
                ctx.audit.emit("approval.requested", result.approval_id)
                ctx.suspend(result.approval_id)
                return
            ctx.audit.emit("tool.finished", result.summary)
            ctx.artifacts.write_if_needed(result)
```

规则：

- 模型输出是**候选**，不直接执行；
- 工具调用串行；有审批先挂起，挂起时不做副作用；
- 挂起时结束当前 `iteration`（`reason=waiting_human`）；恢复后先执行被批准的 `tool_call`，再进入下一 iteration；
- 终止条件：模型不再调工具、迭代上限、预算、取消；
- 没有"计划冻结"；轨迹是 `iteration + tool_call` 序列。

### 3.3 Tool Gateway

```python
async def execute(call):
    spec = registry.get(call.name, call.version)
    validate(call.args, spec.schema)
    decision = policy.evaluate(call, spec)
    audit.emit("policy.decided", decision)

    if decision.deny:
        return ToolResult.denied("policy_denied")
    if decision.needs_approval:
        req = approval.request(call, decision.scope)
        return ToolResult.pending(req.id)

    result = await sandbox.run(spec, call.args)
    return redact(result)
```

内置工具（S1，复用 V8）：

```text
fs.read / fs.write / fs.list
shell.exec
http.read / http.write
knowledge.read
artifact.read
```

错误码：

```text
invalid_args / policy_denied / approval_required
timeout / connection_reset / tool_exception
contract_failed / environment_unavailable
```

### 3.4 Context

```python
class ContextBuilder:
    async def build(self, ctx) -> Context:
        docs = await ctx.knowledge.load(ctx.intent)     # 文档/知识 Adapter，不是知识库 Kernel
        return Context(
            system=ctx.profile.system_prompt(),
            task=ctx.intent,
            recent=trim(ctx.messages, ctx.budget.context_chars),
            docs=cite(docs),
            tools=ctx.tools.descriptors(),
        )
```

规则：

- 规则裁剪，不做模型摘要（S1）；
- 文档片段带 citation；
- 工具/文档内容标记"不可信数据"；
- 超预算按优先级裁剪；secret 不进上下文。

### 3.5 Sandbox

```python
class Sandbox:
    async def run(self, command: Command, *, cwd: str, timeout: int) -> ExecResult: ...
```

S1（复用 V8）：

- 进程隔离 + cwd 限制 + 超时 + 资源上限；
- 明确"防误操作，不防恶意"；
- **shell 网络默认关闭**；`http.read/write` 走 HTTP Adapter 的 host allowlist，不经 shell 网络；
- 命令 allowlist；
- 产物写 Artifact，不写外部路径。

### 3.6 Artifact

- 内容寻址（sha256）；
- 类型：`final_answer / http_trace / document / patch / log`（S1 不再有 `test_suite/test_report`）；
- 元数据在事件库，大内容在文件；
- 不可变；修订产生新版本。

### 3.7 Approval / Policy

- 进程内 Policy：只读免批；写/危险动作审批；
- 审批对象是 **tool_call**，不是 step；
- `request/decision` 幂等；挂起无副作用；
- Secret 只存引用，Tool Gateway 解析；
- 审批展示脱敏参数。

### 3.8 Audit / Trace

- **复用 V8 事件库**：append-only，记录 run/iteration/tool/approval/artifact 关键事实；
- `fold` 重建状态；回放零模型调用；
- Trace：S1 只留 OTel 结构，不强制接后端；
- 不做"重放模型推理"；只做"重建审计视图"。

---

## 4. 数据与事件

### 4.1 事件词汇（S1 上限 12 个）

```text
run.started            run.completed / run.failed / run.cancelled
iteration.started      iteration.ended
model.called
tool.call.finished
approval.requested     approval.decided
artifact.created       policy.decided
```

- 事件名 `domain.action`（过去式/事实）；
- 不使用 `turn.*`、`plan.*`、`step.*`；
- 每个事件必须有 `REQUIRED_FIELDS` 与 fold 处理器。

### 4.2 存储

| 数据 | 位置 | 说明 |
|---|---|---|
| 事件 | `data/v9/events.db`（SQLite） | 复用 V8 `store/writer` |
| 产物 | `data/v9/artifacts/` | 内容寻址 |
| 工作区 | `data/v9/ws/` | 沙箱 cwd |
| 环境/技能/知识 | `data/v9/...` | 复用 V8 适配器 |
| V8 旧数据 | `data/v8/_archive/` | 只读，不迁移（`D-V9-021`） |

不引 Postgres（S1 本地单用户）；`tenant_id` 只留字段。

---

## 5. 失败分类与重试

```text
transient         timeout / 429 / 5xx        → 有限重试
contract          schema/参数/工具合同        → 不重试，记录
permission        policy denied               → 人/终止
environment       service unavailable         → 人/重试
tool             tool_exception               → 记录，交给模型决定下一步
model            invalid output/quota         → 重试/停止（额度耗尽必须停）
```

- 重试只对幂等读/瞬时错误；
- 写操作必须带幂等键；
- 模型不能改写审批结论或伪造工具结果。

---

## 6. 安全

- Secret 只存引用；审批展示 `***`；
- Tool Gateway 统一脱敏；
- 事件/产物/日志不落密码/token；
- Shell/FS 走 Sandbox；
- 网络默认关闭，按需 allowlist；
- 写操作默认审批；
- 文档/工具内容视为不可信数据，不执行其中指令。

---

## 7. Eval / 测试

- 单元：Loop、Tool Gateway、Context、Approval、状态机；
- 合约：Model/Sandbox/Storage/Knowledge Port；
- 集成：SQLite/FS/Sandbox；
- 端到端：S1 的 5 个通用任务（`s1.md` §6）；
- 评测：复用 `jagent/evaluation.py`；`eval_result` 只做事实，不做 LLM judge；
- CI：无真实模型；live 单独 opt-in。

---

## 8. Phase 2/3 扩展点（只留接口）

| 能力 | 接口/触发 | 不在 S1 做什么 |
|---|---|---|
| Profile/App | `profiles/` 目录 | 不建 App 平台 |
| Knowledge Kernel | `KnowledgePort` 可替换 | 不建 chunk/embedding/ACL |
| Multi-Agent | `agent.spawn` 工具接口 | 不建 Coordinator/agent_message |
| 多租户 | `tenant_id` 列 + 默认值 | 不建 tenant/RBAC/RLS |
| 全事件溯源 | 事件库可升级 | 不建 projection/outbox |
| Eval 平台 | `evaluation` 可扩展 | 不建 suite/case/runner 平台 |
| Coding/Ops | 新 Profile 复用 Harness | 不把领域塞进 Harness |

**规则**：扩展点先有 Port/接口，不预先落表；触发条件满足再实现。

---

## 9. V8 复用边界（三档）

### 9.1 原样搬（低风险）

| 模块 | 说明 |
|---|---|
| `harness/sandbox.py` | shell 执行、进程隔离、超时、cwd 限制 |
| `harness/registry.py` | 工具注册、descriptor、schema |
| `harness/tools_v6.py` | fs.read/write/list + PathScopeGuardrail（名字带 v6，实际是当前 fs 工具；后续可改名） |
| `harness/verify.py` + `contract_snapshot.py` | 工具合同求值 |
| `harness/artifacts.py` | 内容寻址产物 |
| `harness/store.py` + `writer.py` | 事件库（SQLite）+ 单写入口 |
| `adapters/http_tools.py` | http.read/write、凭据、脱敏 |
| `adapters/mcp.py` | 外部工具接入 |
| `adapters/knowledge_tools.py` | 知识读取 |
| `agent/model.py` | 模型适配 |
| `config.py` + `config/` | 旋钮外置 |
| `logsupport.py` | 脱敏 |
| `evaluation.py` | 评测投影 |
| `fingerprint.py` | 运行指纹原样 |
| `evaluation.py` | 评测投影；**任务集需重写**（V8 的 API 任务是旧产品） |
| `environments.py` / `knowledge.py` / `skills.py` | 环境、知识、技能 |
| `api/logsink.py` | 日志流 |

### 9.2 改接口搬（中风险）

| 模块 | 改什么 |
|---|---|
| `harness/fold.py` | 折叠逻辑保留，事件类型换 |
| `harness/statemachine.py` | 状态机骨架复用；状态集改为 `queued/running/waiting_human/...`，删除 `planning`/`step` |
| `harness/audit.py` | 审计投影适配新事件 |
| `harness/metrics.py` | 指标口径从 step 改为 tool_call/iteration |
| `harness/human.py` | 审批对象从 step 改成 tool_call |
| `harness/reconcile.py` / `report.py` / `observability.py` | 对账/报告跟新事件 |
| `app/facts_block.py` / `evidence_block.py` | 事实块从"步骤"改成"想/做/看" |
| `api/app.py` | 路由骨架、SSE、错误约定保留；`/chat` turn 语义换 |
| `ui-admin` 外壳 | 布局/设置/日志/技能/环境/对话页保留；**运行详情重做** |

### 9.3 不能搬（plan-first 耦合）

| 模块 | 原因 |
|---|---|
| `app/session.py` / `app/runner.py` | turn/计划编排 |
| `harness/executor.py` | 执行冻结计划 |
| `harness/plancheck.py` / `repair.py` | 计划校验/修复 |
| `agent/llm_planner.py` / `planner.py` | 一次性产计划 |
| `agent/router.py` / `clarify.py` | turn 级意图路由 |
| `timeline.py` / `console.py` / `flow.py` | 投影绑定 plan/step，需重写 |
| 对应测试 | 计划/执行/会话用例重写 |

**铁律**：复用代码时，不得把 `plan.frozen / step.finished / executor / turn` 词汇带进新 loop。

---

## 10. 模块地图（目标）

```text
jagent/
  harness/
    run.py loop.py tools.py context.py sandbox.py
    artifact.py approval.py policy.py audit.py fold.py
    store.py writer.py statemachine.py registry.py verify.py
  adapters/
    model.py http_tools.py mcp.py knowledge_tools.py sandbox.py
  profiles/
    generic.py
  api/
    app.py __main__.py logsink.py
  evaluation.py metrics.py evidence.py ...
ui-admin/           对话 + 运行轨迹 + 环境/知识/技能/日志/设置
```

---

## 11. 与 Roadmap 的对齐

| Roadmap | 本次落点 |
|---|---|
| 03（ReAct / 薄厚） | 单循环；控制面薄、执行面厚；不写计划器 |
| 04（工具系统） | 工具三要素（name/schema/合同）+ MCP Adapter；网关统一出口 |
| 07（控制面/执行面） | Harness 管控制；Tool Gateway 是唯一 IO 出口 |
| 08（单 Agent） | S1 单 Agent；多 Agent 只留 `agent.spawn` 接口 |
| 10（状态） | 事件库 + fold + resume；checkpoint 快照后置（Phase 2） |
| 11（错误分级） | 事件错误码 + 有限重试 |
| 12（护栏） | Policy + 审批 + 沙箱 + 脱敏 |
| 14（可观测） | 事件库 + 审计 + 可选 OTel |
| 15（评测） | 复用 evaluation 投影 + 5 任务 |
| 18（为移除而构建） | 每个组件写明"何时可以删"（`D-V9-022`） |

**"薄"指控制面薄，不是把基础设施删掉。** Loop/Policy/审批/上下文属于控制面，越薄越好；
Sandbox/Registry/Artifact 属于执行面，必须够厚才能可靠。判断标准：控制面代码能否被一页纸讲清；
执行面组件能否独立替换。

---

## 12. S1 默认边界（已定，D-V9-023）

1. **OTel**：S1 只留 span 结构，不接后端；审计以事件库为准。
2. **流式输出**：S1 不做 token 流；模型一次性返回，日志用 SSE。
3. **多会话并发**：S1 串行使用，不做并发隔离。

> 要改这三项：先改 `decisions.md`（新 D-V9-xxx），再改实现；不要"先做一版看看"。
