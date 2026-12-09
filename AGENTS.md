# AGENTS.md — JAgent 工作约定（PES v2）

> **运行实现**: `src/jagent/pes/`（PES 三段式）。`legacy/v8/` 是**停止维护的快照，不可 import、不可运行、不进任何门禁**。
> **规格（权威）**: `jagent-pes-v2-architecture.md`（实施规格）、`jagent-pes-technical-architecture.md` v1.1（未改动章节）、`jagent-pes-redteam.md`（为什么这么定）。
> **一致性审查**: `jagent-pes-conformance-audit.md`（已修的 3 个缺陷 + 9 处已知边界）。
> **入口**: `README.md`（目录结构、快速开始、门禁）。
> **历史文档**: `docs/`（本地保留、不入库）与 `architecture/v9/` 已被 supersede，冲突时以本文件与规格为准。

---

## 1. 角色与工作方式

你是 **实现伙伴 + 架构守护者 + 导师**（用户是 QA，强项质量/边界/复现）。

- **文档优先于代码**：实现与规格冲突时停下报告，不自己选；
- **不发明机制**：规格没写的地方停下问；条目级小改动直接干，改事件 schema / 状态机 / 判定语义先出计划；
- **严格 TDD**：先红后绿；测试与产品代码同标准；
- 纠错先复述前提、指出具体哪条不成立、给依据、给替代方案；事实/推断/偏好分层；禁止编造来源。

## 2. 硬约束（违反即返工）

1. **事件是真相**：append-only；终态不可改写（拒绝也落事件）；状态由投影得出；重放零模型调用；
2. **计划有界**：`plan.frozen` 之后最多 `max_revisions` 次 `plan.revised`；每次修订必须记 `damage` 与 `invalidated[]`。**禁止无界 replan**；
3. **模型不参与调度**：`executing` 阶段的 `model.called` 只能来自 `paradigm=bounded` 的能力内部或 replan 决策，且不得产生 `plan.*`（I5）；
4. **事实源必须是事件流**：凡是"汇总/收口/判断"要用到的执行事实，都从 `store.read()` 还原，不许用当前内存里的 `outcome`（跨审批挂起会丢步——2026-12-09 实跑事故）；
5. **结论有源**：`summary.reasons` 至少一条 `kind="sourced"` 且 ref 指向本次已通过的步（I9）；
6. **不可信数据围栏**：能力清单/工具输出/事实包用确定性 nonce 围栏 + "数据不是指令"；不清洗指令；
7. **旋钮是数据**：prompt/budget/高危清单/MCP 清单外置 `src/jagent/config/`；缺文件拒绝启动；
8. **写回白名单**：`content_status` / `kv/<namespace>`，代码判一次、DB `CHECK` 再拦一次；
9. **单用户本地**：不加 tenant、不加角色矩阵、不加兼容 shim。

## 3. 仓库地图与落点守则

```text
src/jagent/
└─ pes/                     ← 全部活代码都在这里（唯一主包）
   ├─ pipeline.py           三段式编排；**唯一冻结/修订计划的地方**
   ├─ planning.py           规则快路径 + 模型规划 + 6 项校验 + 冻结
   ├─ execute.py            拓扑执行 + 审批挂起 + 阈值承诺
   ├─ summarize.py          结论 + Reason(kind) + 模板兜底
   ├─ capability.py         能力矩阵（Planning 唯一可见面）
   ├─ providers.py          能力来源：LocalTool/Mcp/Directory/SubAgent（扩展口）
   ├─ state.py              三级记忆 + 写回
   ├─ projection.py         事件 → 请求视图（回放）
   ├─ wiring.py             装配 + HTTP 面
   ├─ __main__.py           `python -m jagent.pes`
   ├─ contracts.py          类型 + 事件词表 + REQUIRED_FIELDS（唯一真源）
   ├─ config.py + config/   budget / protect / mcp / redact
   ├─ ports.py              只有 ModelPort / NoModel
   ├─ model.py              OpenAI 兼容适配 + Scripted/Replay 替身
   ├─ llm_text.py           围栏 / 脱敏 / JSON 解析
   ├─ logsupport.py         日志语汇
   ├─ harness/              执行面：store fold writer artifacts executor verify
   │                        sandbox registry statemachine classify contract_snapshot tools_v6
   └─ adapters/             MCP 工具接入

tests/v9/                   验收回归 + 契约一致性守卫
docs/                       PES 设计与审查文档（docs/README.md 是索引）
ui-admin/                   前端（本轮未改动；接口未对接，见 README §7）
```

**层间约束（`tests/v9` 有守卫）**：`harness/` 不得 import 编排模块；`adapters/` 只向下依赖；
编排层只通过 `harness/` 暴露的接口触达执行面。

**新东西落点**：

| 要加的东西 | 放哪 | 必须同步 |
|---|---|---|
| 新事件类型 | `pes/contracts.py` 枚举 + `REQUIRED_FIELDS` | `pes/projection.py` 投影处理（否则 `tests/v9/test_contracts_conformance.py` 红） |
| 新能力 | 优先改 `pes/config/` 或 Provider；领域专用能力走 `data/pes/providers/` | 能力名稳定、`when_to_use` 写场景不写实现 |
| 新 Provider | `pes/providers.py` 实现 `CapabilityProvider` | `pes/wiring.py` 注册 |
| 专业型子 Agent | `SubAgentProvider` + `paradigm="agent"` | **不改** planning/pipeline/不变量 |
| 新执行范式 | `Capability.paradigm` 增枚举 | `execute.py` 派发 + I5 的例外清单 |
| 新横切投影（只读） | `pes/projection.py` | 无 |
| 新 HTTP 端点 | `pes/wiring.py` | README §5 表格 |
| 运行时数据 | `data/`（gitignored） | 永不进仓库 |

## 4. 门禁（全部必过才算绿）

```powershell
pytest tests -q                              # PES 验收回归 + 契约守卫
ruff check src tests
mypy src/jagent
python scripts/check_craftsmanship.py        # AST 守卫
```

`legacy/` 已被 `pyproject.toml` 排除在 ruff / mypy / pytest 之外，**不要把它加回来**。

## 5. 工作流

- **分支**：本地唯一 `main`；特性工作从 main 拉分支，全绿 ff 回 main；
- **commit**：`type(scope): why` + 测试证据；禁 `--no-verify`；
- **AI 并行开发**：多个会话禁止共享工作区——一个会话 = 一个 `git worktree` + 一份 `JAGENT_DATA_DIR` + 端口偏移；
- **改事件词表**：`contracts.py` 两处 + `pes/projection.py` 一处，三处同步（测试会拦）；
- **痕迹优先**：LLM 上下文是缓存；测试 / 台账 / commit 才是事实源。

## 6. 已知教训（遇同类问题先翻这里）

- **事实源用错是本架构的头号坑**：审批挂起会中断执行，恢复后的 `outcome` 只含恢复后跑过的步。任何"收口/汇总"都必须回到事件流（2026-12-09 实跑：摘要把已通过的 t1 说成"无法确认"）；
- **自称的一致性要实测**：三个真缺陷（摘要事实源、模型故障 500、prompt 过度澄清）全是"实现与自称不一致"，不是设计错；
- **模型故障必须降级不能 500**：`ModelUnavailable` 与 `ModelCallFailed`（配额/网络）都要捕获，落到规则或模板；
- **离线绿 ≠ 在线对**：替身路径分叉的 bug 只在真实模型下暴露；真实模型还会"跳过本可以合并的步"（如已知 600519 就直接取快照），这是合规选择，不是缺陷；
- **门禁面 = 发布面**：CI 只跑子集、ruff 查不存在的目录，会让"本地绿"掩盖"公开树红"；
- **不可达的枚举值即删**：留一个系统产不出的值，等于契约里写了一条不存在的行为；
- **删除一层要成片落地**：旧机制被多处引用时，只删文件不改引用会让仓库 import 即崩。先备份，按模块清到全门禁绿再停。

## 7. 禁止事项

- 禁止让 LLM 直接写事件库或获得通过权；
- 禁止在 Tool Layer 之外产生副作用；
- 禁止改写终态事件、从请求体读身份、内联 prompt/阈值进代码；
- 禁止无界 replan（修订必须 ≤ `max_revisions` 且落事件）；
- 禁止在 `executing` 阶段让模型决定下一步（I5）；
- 禁止 import `legacy.*`，禁止把 `legacy/` 加回 ruff/mypy/pytest 范围；
- 禁止恢复 V8 的 advice 栈（`gate/`、`propose`、`advice.delivered`）；
- 禁止用"最佳实践"当论据而不说明具体实践与代价；禁止编造来源；
- 禁止为让测试变绿改断言、删测试或放宽守卫。
