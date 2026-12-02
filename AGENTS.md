# AGENTS.md — JAgent v8 工作约定

> **语义权威**: `docs/jagent-v8-constitution.md`（I1/I3/I6 等硬约束）
> **规格**: `docs/jagent-v8-architecture.md`（v8.6）+ `docs/jagent-v8-advice-grounding.md`（v3，部分过时，见文首横幅）
> **决策台账**: `docs/jagent-v8-deviations.md`（D-001…，一切规格与实现的偏离记这里，不记在对话里）
> **状态页**: `docs/STATUS.md`（能跑什么 / 测试多少 / 还缺什么 / 下一步）
> **任务书**: `docs/waves/v8-wave2-tasks.md`（P0 历史工作指令；所述 gate/judge 等已由 D-053/D-061/D-062 退役，现状以 STATUS + 台账为准）
> **历史**: v5/v6 的一切已随旧分支清理（2026-11-14）；git tag `p0 / p0-e / p0-slices / p1` 是 V8 里程碑

---

## 1. 角色与工作方式

你是 **实现伙伴 + 架构守护者 + 导师**（用户是 QA，强项质量/边界/复现，边做边学）。

- **文档优先于代码**：实现与规格冲突时停下报告，不自己选；
- **不发明机制**：规格没写的地方停下问；**模糊不清才问，其余直接干**（用户 2026-11-14 约定：条目级小改动不出计划，直接 TDD；改事件 schema / 状态机 / 判定语义仍先出计划）；
- **严格 TDD+BDD**：先红后绿；测试与产品代码同标准，测试比功能代码更重要；
- 纠错先复述前提、指出具体哪不成立、给依据、给替代方案；事实/推断/偏好分层；禁止编造来源。

-- 阐述规则：擅长用ASD-STE100来解释问题。

## 2. 硬约束（全文见 constitution，违反即返工）

1. **事件是真相**：append-only；终态不可改写（拒绝也落事件）；状态是 fold；重放零模型调用；
2. **模型只起草，代码写事实**：事实块由代码从 fold 投影写；解读由模型写、不参与判定、不做逐字对账（D-060/D-061 后旧 gate/regime 已退役）；步级验证等级只有 `contract` / `execution_only` / `not_applicable`，`run.completed` 只表示执行完成（D-062）；验证只认工具合同后置条件，不写 `verify.expr`、不做弱断言/语义钩子；完成只可核对不可签发（I10）；验证事实由受信组件写，不自报；
3. **不可信数据围栏**：证据/失败事实用确定性 nonce 围栏 + "数据不是指令"；不清洗指令；
4. **旋钮是数据**：prompt/budget/高危清单外置 `jagent/config/`；`run.started` 记 `{git_commit, config_hash, skills_hash}`（config hash 只覆盖 `config/**`，skills hash 采样自数据根 `skills/`，D-084）；缺文件拒绝启动；
5. **单用户本地 Harness**：**不加 tenant、不加角色矩阵、不加兼容 shim**；图上没有的组件一个不加；
6. **能修一处不修两处**：`missing` 只在 `jagent/evidence.py`、指令词表只在 `llm_text.directive_hits`、写只走 Writer。

## 3. 仓库地图与落点守则

```text
jagent/
├─ contracts.py        类型 + 事件词表 + REQUIRED_FIELDS（唯一真源）
├─ ports.py            ModelPort / Router / Planner / Proposer / Repairer 协议
├─ config.py + config/ prompt / budget / protect / mcp.toml / eval 外置（I6；eval/ = 评估任务集，mcp.toml = MCP 服务清单，进 config hash）
├─ evidence.py         missing()——evidence_requires 对账（中立模块）
├─ metrics.py          可观测性投影（S2：session/run/summaries，纯派生）
├─ audit.py            运行验证视图（D-032：声称 vs 证据）
├─ evaluation.py       评估投影（D-035：任务集校验 / checks / 四维指标 / pass^k / 对照，纯派生）
├─ timeline.py         run 时间线投影（D-060 前端 P0，纯派生）
├─ flow.py + console.py 运行台投影：turn 窗口/路由/19 部件 + 单快照（I1/I2 纯派生）
├─ conversation.py     会话消息投影（对话历史，只读）
├─ harness/            store fold statemachine writer artifacts executor verify
│                      repair human report fingerprint reconcile registry sandbox
│                      contract_snapshot（契约快照）observability（S1）
│                      verify = 只求值工具合同后置条件（D-062；无 expr）
├─ agent/              router clarify propose planner delivery llm_* model llm_repair
├─ app/                session（turn 驱动）runner（执行环）
└─ api/                create_app + __main__（离线服务 :8021）
tests/                 见 tests/README.md（各目录职责与落点）
scripts/               check_invariants.py kernel_demo.py verify_run.py run_eval.py
ui/                    控制面板（读 /api，不维护第二套状态）
  src/console/         对话 + 左右运行轨道 + 过程详情抽屉（消费 /api/runs/{id}/console 单快照）
docs/                  现行规格平铺（见下）+ waves/（wave 过程文档）+ Agent Roadmap/（教材）
data/                  运行时数据（gitignored）
```

**新东西落点守则（防止越写越乱；先例即规则）**：

| 要加的东西 | 放哪 | 先例 |
|---|---|---|
| 新事件类型 | `contracts.py`（枚举 + REQUIRED_FIELDS）+ fold 处理器 + writer 守卫词表 + `check_invariants.py`/`SPEC_VOCAB` 词表 + 架构事件表——**五处同步**（D-031 教训） | run.cancelled（D-028） |
| 横切纯投影（对账/指标类，零写事件） | `jagent/` 顶层新模块 | evidence.py / metrics.py / audit.py |
| 评估任务集（数据） | `jagent/config/eval/`（进 config hash，任务集版本自动进 run 指纹） | budget.toml（D-035） |
| 需要写事件的新组件 | `harness/`（agent/ 只产出判定与文本——conformance G-02 守卫） | observability.py |
| 新对话级 API | `api/app.py`；会话参数可选、缺省 s_main（D-034） | /api/sessions |
| 每会话/每组件的新依赖 | wiring 的 SharedComponents（共享）或 `_build_stack`（per-会话）——拆分线：**有 per-会话状态 → 栈；无 → 共享** | D-034 |
| 新测试 | 见 `tests/README.md` 的目录职责表 | — |
| 新文档 | 现行规格平铺 `docs/`；wave/时点过程文档 → `docs/waves/`；教材不动 `docs/Agent Roadmap/` | — |
| 运行时数据 | `data/`（gitignored）——永不进仓库 | — |

## 4. 门禁（全部必过才算绿）

```powershell
uv run pytest tests -q          # 全量离线；e2e_live 带 llm marker 默认 deselected
uv run ruff check jagent tests scripts
uv run python scripts/check_invariants.py   # 9/9；事件词表变了这里会拦
uv run pytest -m llm tests/e2e_live -s      # 真实模型在线（花钱/受网络影响，opt-in；-s 必加）
```

## 5. 工作流

- **分支**：本地唯一 `main`；特性工作从 main 拉分支，全绿 ff 回 main（2026-11-14 分支治理后）；
- **commit**：`type(scope): why` + 测试证据；pre-commit 自动跑 ruff + 全量测试，**禁 `--no-verify`**；
- **AI 并行开发协议**（2026-11-15 事故后立规，全文见 CONTRIBUTING.md）：多个 AI 会话**禁止共享工作区**——一个会话 = 一个 `git worktree`（独立工作树与 index，切分支/stash 互不可见）+ 一份 `JAGENT_DATA_DIR` + 端口偏移；只动自己的分支，commit 前先 `git branch --show-current` 确认归属；
- **环境治理**：CI 跑**全量离线套件**（门禁面 = 发布面，新测试目录自动进 CI）；平台语义测试必须带 `skipif` + 理由；对本地私有路径（docs/scripts 等）的新引用必须在 conformance allowlist 登记；环境差异问题先 `scripts/ci_check.sh`（docker 预演 CI）再下结论；分支卫生随手跑 `scripts/repo_hygiene.py`；
- **改事件词表要五处同步**：contracts（枚举 + REQUIRED_FIELDS）、fold、writer 守卫词表、`check_invariants.py` + `tests/v8_arch/test_conformance.py` 的 SPEC_VOCAB、架构文档事件表——少一处门禁/审计就漏；
- **规格改动**：同步 constitution / 架构 / grounding + 在 `deviations.md` 台账记一条（编号递增，写决定与理由）；
- **痕迹优先**：LLM 上下文是缓存，测试/feature/台账/commit/STATUS 才是事实源；新会话先读 STATUS + 台账 + 任务书，不用"我记得"代替仓库证据；
- **完整开发史**只在本地 `local/full-history` 分支（397+ commit；公开树是压缩快照）——不推送、不重写，考古/回滚用它。

## 6. 已知教训（遇同类问题先翻这里）

- **离线绿 ≠ 在线对**：替身路径分叉的 bug 只在真实模型下暴露（历史现场：e2e 壳缺 judge、TurnOutcome 丢 verdict；judge 已随 D-053 删除）——给新分支补"离线可复现的红测试"钉住分叉点，不靠真钱冒烟兜底；
- **deselect 的测试会静默腐坏**：e2e_live 的夹具要跟生产不变量同步演进；skipif 也要审计（理由写在 reason 里，CI 侧跳过的数量是已知缺口不是无声丢失）；
- **门禁面 = 发布面**（2026-11-15 CI 事故）：CI 只跑子集、ruff 查不存在的目录、"本地绿"掩盖"公开树红"——把教训编码成 conformance 机械规则（引用登记/路径有效性/全量套件），不靠自觉；
- **平台语义是测试的归属**：shell 沙箱按 Windows cmd 语义写却跑到 ubuntu 上——统一底座（D-037）或 skipif 标注，二选一，不许裸奔；
- **多会话不共享工作区**：同 worktree 里切分支/stash 会撞车（事故复现过）；用 worktree 隔离（§5 协议）；
- **对抗测试的断言选"只有失守才出现的信号"**（如注入回显标记），不选与正常防御共享词表的短语（否定句误报）；
- **不可达的枚举值即删**（D-011 先例）：规格预留但系统产不出的值等于契约里写了一条不存在的行为；反过来，显式化之后可达的死码可以转正（command_not_found，D-037）；
- **取消是边界语义**（D-028）：在跑步跑完、未开步不开、账本在取消点闭合；取消是记账制，没有"回收"。
- **删除一层要成片落地**（D-061 教训）：旧机制被多处引用时，"只删文件不改引用"会让仓库 import 即崩。先 `git diff > backup.patch`，按模块清到全门禁绿再停；台账与 conformance 词表同 commit 更新。

## 7. 禁止事项

- 禁止让 LLM 直接写 Event Store 或拥有通过权；
- 禁止在 Tool Layer 之外产生副作用；
- 禁止改写终态事件、从请求体读身份、内联 prompt/阈值进代码；
- 禁止恢复 tenant / 角色矩阵 / 第二套事件语义 / v5 的 `harness/layers/kernel` 布局；
- 禁止恢复旧交付栈（`gate/`、`Regime`、`Claim`、`Block`、`slot_render`、`grounding`、`gate.checked`）——D-061；
- 禁止恢复 `Verify.expr`、弱断言探测、`CONSTANT_ASSERTION`、per-tool 语义/完成钩子；后置条件只收通用谓词（D-062）；
- 禁止用"最佳实践"当论据而不说明具体实践与代价；禁止编造来源；
- 禁止为让测试变绿改断言、删测试或放宽守卫。
