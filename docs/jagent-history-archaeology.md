# JAgent 架构考古：六次绕圈、哪些是有意为之、哪些可以删

> 方法：读 git 全量历史（`local/full-history` 397 提交 + 公开树 164 提交），统计"建了又删"的文件、目录存活区间、决策台账（D-001…D-034）、以及当前树里的死符号。
> 所有数字可复现；命令写在文末。
> **口径提醒**：`docs/` 从 2026-11-15 起被移出仓库（`018a4ee`），所以 **D-035…D-092 的台账正文从未入库**，只剩提交消息里的引用。下文凡涉及后期决策，注明了证据来源。

---

## 0. 结论先行

1. **真正留下来的只有约 9.8k 行**（`src/jagent/pes/`），而历史上一共增删过 **428k 行**。删掉的行占新增的 **80%**。
2. **59% 的文件是"建了又删"**：曾新增 1,240 个文件，其中 736 个在今天的树里已不存在。
3. **一半的提交与文档有关**：397 个提交里 179 个（45%）触及 `JAgent-docs/`——而这套文档最终被整体删除。
4. **最贵的一圈是"判定权"**：`judge → gate → regime → grounding → slot_render` 四代语义闸门，最后被 D-062 一句话否掉：*验证只认工具合同的后置条件*。
5. **最快的一圈是测试平台**：12-05 提交（`9f4287d`，Spec/TestPlan/TestRun + 前端），**12-06 就删掉**（`cf7d541`，−10,613 行）。存活 1 天。

---

## 1. 量化总账

| 指标 | 数值 |
|---|---:|
| 全量提交（6/01–11/15） | 397 |
| 公开提交（11/15–12/09） | 164 |
| 历史累计新增行 | +428,658 |
| 历史累计删除行 | −345,796 |
| 曾新增文件（去重） | 1,240 |
| 当前 HEAD 文件数 | 283 |
| **建了又删、HEAD 已不存在** | **736（59%）** |
| 触及 `JAgent-docs` 的提交 | 179 / 397（**45%**） |
| 当前活代码 | `src/jagent/pes/` 36 模块 / 9,817 行 |

### 1.1 白做的目录（按"建了又删"的文件数）

| 文件数 | 目录 | 说明 |
|---:|---|---|
| 110 | `frontend/src` | 第一代前端，整体被替换 |
| 73 | `JAgent-docs/harness` | 文档体系里最厚的一块 |
| 49 | `_archive/v6` | 主动归档的 v6 内核 |
| 38 | `harness/core` | v6 内核第一代 |
| 25 | `harness/runtime` | v6 内核第二代（10/18–10/29，仅 11 天） |
| 24 | `JAgent-docs/project` | |
| 22 | `_archive/qa-scratch` | 手工 QA 草稿 |
| 22 | `harness/tools` | v6 工具层 |
| 17 | `harness/api` | v6 API 层 |
| 10 | `harness/models` | v6 模型层 |

### 1.2 四次"大删除"（按删除行数）

| 提交 | 日期 | 删掉的东西 | 规模 |
|---|---|---|---:|
| `ffc0ca1` | 11-22 | 旧交付控制平面（语义闸门那一套） | −3,805 |
| `4d7c8a3` | 12-06 | `ui/` 控制台（SYS.CONSOLE） | −8,917 |
| `cf7d541` | 12-06 | 测试平台产品层 | −10,613 |
| `2efd5e1` | 12-09 | V8 全部代码 + 归档 + 历史文档 | −46,422 |

前三次是你自己删的，第四次是我删的——**但它们删的是同一件事的不同化身**。

---

## 2. 时间线与六次绕圈

```text
6/01 ── 11/08 ── 11/15 ─ 11/22 ─ 12/02 ─ 12/05 ─ 12/06 ── 12/09
  │      │        │       │       │       │       │        │
  v6 内核（harness/core|tools|api|models|runtime）         │
         │        │       │       │       │       │        │
         v8 重写（jagent/ + _archive/v6）                  │
                  │       │       │       │       │        │
                  v8 产品化（judge 退役 → advices → 交付）  │
                          │       │       │       │        │
                          闸门全拆（D-060/061/062）        │
                                  │       │       │        │
                                  SYS.CONSOLE          │        │
                                          │       │        │
                                          测试平台 + ui-admin
                                                  │        │
                                                  删测试平台 + 删 ui/
                                                           │
                                                          PES（本仓库现状）
```

### 圈 1 · 「谁来判定模型做对了」

- **想解决的问题**：模型说"完成了"不算数。
- **做了什么**：四代语义闸门——
  1. `judge`（LLM 当裁判，`test_t2_judge.py`）
  2. `gate`（规则 + `policy.md` + `rules.py`）
  3. `regime` / `grounding`（分格交付、证据对齐）
  4. `slot_render` / `Claim` / `Block`（槽位与断言渲染）
- **证据**：公开快照 `7945078` 里仍保留 `jagent/gate/{policy.md,rules.py}` 与 `tests/v8_gate/test_t2_judge.py`；`ffc0ca1`（11-22）一次性 −3,805 行删掉交付控制平面；`3e34698`（D-062）再删 `verify.expr`，只留工具合同的四个后置条件。
- **存活**：`gate/` 在公开树里只活了 **7 天**（11-15 → 11-22）。
- **结局**：**问题被换了一个问法解决**——从"模型说得对不对"改成"工具调用的合同后置条件是否成立"。前者不可判定，后者可判定。
- **教训**：这不是"没想清楚"，而是**用了四代才发现问题本身提错了**。代价：约 4 万行。

### 圈 2 · 「内核要不要分层」

- **v6 第一代**：`harness/{core, tools, api, models, execution, evaluator, replay}` —— 8 个子包，最细粒度分层（6/01–10/18）。
- **v6 第二代**：`harness/runtime` 单包重构（10/18–10/29，**11 天**）。
- **v8**：`jagent/harness/` **扁平 13 个模块**（11/08 起），先把 v6 整体放进 `_archive/v6`（49 个文件）。
- **PES**：`jagent/pes/harness/`——**又包了一层**（因为我按"编排/执行面/适配"分了三层）。
- **数据**：v6 分层内核 + runtime + tools + api + models 合计 112 个文件，全部"建了又删"。
- **判定**：这一圈里**唯一沉淀下来的判断**是"执行面要厚、控制面要薄"（Roadmap 07 篇）；分层形式本身在两年里换了三次，每次都推倒重来。

### 圈 3 · 「产品是什么」

| 代 | 时间 | 产物 | 命运 |
|---|---|---|---|
| 1 | 6/03–10/31 | `frontend/`（110 文件） | 整体替换 |
| 2 | 10/31–12/06 | `ui/` SYS.CONSOLE（星座图/五相环/命令台） | 12-06 删除（−8,917） |
| 3 | 12-05– | `ui-admin/` + **测试平台**（Spec/TestPlan/TestRun） | 测试平台 **1 天后删除**（−10,613） |
| 4 | 12-09 | 复用 `ui-admin/`，后端换成 PES | 现在这套 |

- **想解决的问题**：从"Agent 能跑"到"Agent 能当产品"。
- **做过的产品形态**：API 测试平台 → 内容/流量决策（GrowBrain 参考）→ 通用 Agent（PES）。
- **关键事实**：`9f4287d`（12-05 测试平台）与 `cf7d541`（12-06 删除）之间**只有一天**。这说明删除不是因为"做错了"，而是因为**方向判断在提交当天还没定**。
- **唯一没白做的**：`ui-admin` 的页面骨架被复用了两次（V8 产品 → PES 兼容层）。

### 圈 4 · 「plan-first 还是 ReAct」

- **V8（5 个月）**：plan-first，`plan.frozen → executor → verifier`。
- **V9 设计（12-06）**：判定 plan-first 是"病毒式耦合"，改 ReAct，并在 `decisions.md` 写死 `D-V9-017：禁止 plan-first`。
- **PES（12-09）**：**回到 plan-first**，但删掉无界 replan、加上损伤阈值。
- **真相**：V8 的问题不在 plan-first，在两处：
  1. 失败后**无界 replan**（改计划改到失控）；
  2. 判定权错位（圈 1）。
- **证据**：外部研究（arXiv:2611.19663）——"全串行计划的损伤容忍度约为并行计划的 1/w"，最优策略是**阈值**而不是"禁止 replan"。我据此把 `plan.revised` 恢复成有界事件。
- **代价**：V9 的全套文档（`architecture/v9/` 7 篇）在 `2efd5e1` 里被删；从写下"禁止 plan-first"到推翻它，**3 天**。

### 圈 5 · 「文档当事实」

- **规模**：`JAgent-docs/` 179 个提交、`docs/` 50 个提交。文档目录里曾有 PRD v3.3/v3.4/v3.5、ADR-001…016、reviews（20+ 篇）、reports、plans、testing。
- **结局**：`018a4ee` 把 `docs/`、`scripts/` 移出仓库（"local-only"）；`2efd5e1` 把本地 docs 也删了。
- **最贵的一处**：**决策台账 D-035…D-092 从未入库**（11-15 之后 docs 被 gitignore），我在 12-09 删除它们时，这 57 条决策的正文彻底丢失，只剩提交消息里的编号引用。
- **数字**：45% 的提交在写文档，而文档最后没有一处进入历史记录。

### 圈 6 · 「两套类型」

- `harness/tools_v6.py`（547 行）从 v6 vendored 过来，自带第二套 `ToolSpec` / `ToolEnvelope` / `ToolCall`。
- 与 `contracts.py` 的 `ToolSpec` 同名不同源，**"哪个才是我调用的工具"在代码里没有唯一答案**。
- 已在 `0f34788` 删除（连带 `_LEGACY_CODES` 映射表、`_from_legacy` 适配）。

---

## 3. 哪些是**有意为之**（而且活过了三次重写）

这些在 v6 → v8 → PES 三次重写里**都保留、只换过名字**。它们是你真正想清楚的部分：

| 设计 | 为什么是它 | 证据 |
|---|---|---|
| **事件溯源 + append-only + digest 链** | 唯一能回答"当时到底发生了什么"的机制 | `harness/store.py` 从 v6 活到 PES，schema 只加过列 |
| **终态吸收**（终态 run 拒绝任何后续事件） | 一个 run 只有一个结论，幂等 | `D-015`；`writer._apply_terminal_guard` |
| **工具合同 + 后置条件（四个通用谓词）** | 把"对不对"降维成"可判定" | `D-062`；`verify.py` 只有 4 个 `postcondition` |
| **读回对账**（写后读回、删后校验不存在） | 工具自报 `ok` 永远不是证据 | `executor._read_back_observation` |
| **不可信数据围栏**（确定性 nonce + "数据不是指令"） | 工具输出会夹带指令 | `D-003`；`llm_text.make_fence` |
| **沙箱 + 高危清单 + 不可逆必审批** | 防误操作而非防恶意，边界诚实 | `sandbox.py`、`protect.toml`、`fs.delete` 的 `IRREVERSIBLE` |
| **配置外置 + 运行指纹** | 事后能回答"哪版配置跑的" | `D-023`；`config_hash` |
| **单用户本地、明确拒绝多租户** | 少写两个数量级的代码 | `D-V9-003`，PES 沿用 |

> 这八条的共同点：**都能"用代码判定"，不依赖模型自觉**。你每次绕圈绕远了，都是因为想加一条"依赖模型自觉"的机制。

---

## 4. 哪些是**历史遗留**（今天还在，但已无消费者）

这一节基于当前代码扫描（`src/jagent/pes/`，排除定义处）。

### 4.1 完全无引用的类型（`contracts.py` 972 行里约 200 行）

| 类型 | 除 `contracts.py` 外引用 |
|---|---|
| `IntentDecision` | 无 |
| `Question` | 无 |
| `Advice` | 无 |
| `Citation` | 无 |
| `EvidenceReq` / `EvidenceItem` / `EvidenceBundle` | 无 |
| `ClarifyDraft` / `ReplyDraft` / `AdviceDraft` | 无 |
| `MemoryEntry` / `MemoryDraft` | 无 |
| `Delivery` / `RunVerdict` / `StepReport` | 无 |
| `OnFail` | 无 |

### 4.2 无生产者的事件类型（历史：已于 B 级清理删除）

`TURN_RECEIVED`、`INTENT_ROUTED`、`INTENT_CONFIRMED`、`SLOT_UPDATED`、`TURN_ENDED`、`STEP_FINGERPRINTED`、`STEP_INVALIDATED`、`ENV_FINGERPRINTED`、`ADVICE_DELIVERED`、`MEMORY_PROPOSED`、`MEMORY_RESOLVED`、`REPORT_RENDERED`、`PLAN_AMENDED`、`STEP_STATE_CHANGED`。

**共 14 个事件类型：PES 不发、投影不认、只有 `fold.py` 里那段死代码在"处理"它们。**
2026-12-13 的 B 级清理已把事件成员、fold handler、writer 展开与 statemachine 的
stale 支路一并删除；旧账本里的这些类型由 `EventStore.read` 校验哈希链后跳过。

### 4.3 连带的历史包袱（清理后状态）

| 位置 | 内容 | 说明 |
|---|---|---|
| `harness/fold.py` | 14 个事件处理器 + Session/turn 投影 | 已删除；PES 只折叠 run 状态与 `tool_snapshot` |
| `harness/writer.py` | `step_to()`、`_expand_amended()` | 已删除；PES 不产生 `plan.amended` |
| `harness/statemachine.py` | step 的 `stale` 状态 | 已删除；PES 不对账、不标 stale |
| `compat.py` | 前端旧字段形状 | **有意为之**：前端零改动的代价；PES 原生接口不受影响 |

---

## 5. 哪些是**为解决已经不存在的问题**而引入的

| 机制 | 它当时想解决的问题 | 为什么问题不存在了 |
|---|---|---|
| `judge` / `gate` / `regime` / `grounding` / `slot_render` | "模型说完成了不算数" | 改由**工具合同**判定；语义对错不再由系统判定 |
| advice 路径（`propose` / 槽位 / 澄清 / 免责声明） | "股票该不该买"这类**建议型**问题 | 产品方向改为通用执行型 Agent，不给建议 |
| 测试平台（Spec/TestPlan/TestRun） | "让 Agent 做 API 测试" | 产品方向放弃；且 `redaction-before-truth` 让断言拿不到原始响应（结构性阻断） |
| `ui/` SYS.CONSOLE（星座图/五相环/命令台） | "看不懂 Agent 在干嘛" | 被 `ui-admin` 的运行详情取代 |
| "被测环境"（base_url + auth + headers + TLS） | 多被测 API 系统 | PES 里环境 = MCP 服务 + 凭据 |
| V9 的 ReAct（`D-V9-017`） | "plan-first 太死" | 真问题是缺**阈值承诺**，不是执行模型选错 |
| 多租户 / RBAC / `tenant_id` | 未来多用户 | 明确"将来用户也不多"，PES 只留字段不留实现 |
| 技能包（`SKILL.md` 安装/卸载） | 能力按需加载 | PES 的能力矩阵（Provider）已覆盖；技能页现在是空态 |

---

## 6. 可安全移除清单

### A 级 · 确定安全（零消费者，删了编译器立刻告诉你）

| # | 删什么 | 规模 | 风险 |
|---|---|---:|---|
| A1 | `contracts.py` 里 §4.1 的 16 个 dataclass | ~200 行 | **零**：除定义处外无任何引用 |
| A2 | `compat.empty_domain()` 只剩 `skills` 一处在用 → 内联掉 | ~20 行 | **零** |

合计 **≈220 行**，删完 `contracts.py` 从 972 → ~770。

### B 级 · 需联动改（删一个必须同时删另一个，否则 import 就崩）

| # | 动作 | 联动范围 |
|---|---|---|
| B1 | 删 14 个无生产者的事件枚举 + `REQUIRED_FIELDS` 条目 | **必须同批**删 `fold.py` 的 14 个 handler、`writer.py` 的 `_expand_amended`/`step_to`、`statemachine` 的 stale 支路、`tests/v9` 的废弃清单。这是**一次耦合改动**，估 ~180 行，改完重跑 `test_pes_acceptance` + `test_compat_api` |
| B2 | 把 `fold.py` 收窄成"只折叠 PES 实际用到的 12 个事件 + run 状态" | `writer` 的终态守卫依赖 `fold(world)`；与 B1 是同一件事的两半，建议合并做 |
| B3 | 技能页：接真实现，或从导航摘掉 | 现在返回空形状，属"看得见但不работ" |

### C 级 · 不建议动

| 对象 | 原因 |
|---|---|
| `compat.py` | 前端的唯一契约；删了页面就白屏 |
| `harness/contract_snapshot.py` | `plan.frozen` 的 `tool_snapshot` 依赖它做派发前复核 |
| `harness/sandbox.py`（768 行） | 命令白名单/路径逃逸检查是安全边界，不能按"行数大"删 |
| `harness/registry.py`（710 行） | 五个内置工具的 spec 与实现都在里面；`tools_v6` 已合并 |

---

## 7. 绕圈的五种模式

1. **用"再加一层"回应"对上一层不信任"。**
   `judge` 不信 `verify` → `gate` 不信 `judge` → `regime` 不信 `gate` → `slot_render` 不信 `regime`。层数从 1 涨到 4，**信任没有涨**，因为每层都在猜语义。真正的解法是**把问题降维**（合同后置条件）。

2. **换执行模型，而不是换失败策略。**
   plan-first 出问题 → 换 ReAct（V9）→ 又换回 PES。三次里唯一真正有效的那一刀是"**删掉无界 replan，改成阈值**"，而它跟执行模型无关。

3. **产品层与内核层交替重写，没有一次同时验证。**
   `frontend → ui/ → ui-admin` 与 `core → runtime → 扁平 harness` 交错发生。每次重写都只验证了一半（要么前端能开、要么内核能测），所以下次必然再改另一半。

4. **文档先行，但文档不入库。**
   45% 的提交在写文档，`docs/` 却是 gitignore 的。结果是：**决策的正文丢了，只剩编号**。这是最贵的一处——它让每一次重写都缺少"上次为什么这么定"。

5. **为"未来可能需要"先抽象。**
   多租户 `tenant_id`、多环境、多 Agent `agent.spawn`、技能包、知识库 Kernel——全部保留接口、全部没实现，全部在 PES 里变成"空态页"或"只留字段"。

---

## 8. 代价核算与"如果重来"

| | 数值 |
|---|---:|
| 新增 | +428,658 行 |
| 删除 | −345,796 行 |
| 今天留下的活代码 | 9,817 行 |
| 净留存率 | **2.3%** |
| 光"建了又删"的文件 | 736 个 |

**最短路径**（用今天的认知回推）：

```text
第 1 周：事件库（append-only + digest + 终态吸收）+ 工具合同 + 沙箱
第 2 周：执行器（DAG/拓扑 + 产物 + 读回对账）+ 审批挂起
第 3 周：三段式编排（Planning 只拆任务 / Execute 零模型 / Summarize 收口并写回）
第 4 周：阈值承诺（retry/repair/replan/abandon）
第 5 周：能力矩阵 + Provider（本地工具 / MCP）
第 6 周：HTTP + 前端接线 + 两条验收链路
```

约 **8k 行、6 周**。你今天拥有的东西，差不多就是这个——只是花了 **6 个月、428k 行、六次绕圈**才收拢到它。

**但这六次不完全是白费**：那 8 条"有意为之"（§3）里有 6 条是**在绕圈中打出来的**，不是一开始就想清楚的。例如"工具自报 ok 不算证据"（读回对账），是被 judge 误判打到没脾气之后才立的规矩。**绕圈的产出不是代码，是那 8 条判定标准。**

---

## 9. 建议的下一步（按性价比）

1. **删 A 级 330 行**（零风险，让内核回到"只做它声称的事"）。
2. **收窄 `fold.py`**（B1），这一步把"PES 只依赖 12 个事件"从说法变成事实。
3. **技能页二选一**：接真实现，或从导航摘掉。别留"空态页"。
4. **写一次 `docs/decisions.md` 并入库**——把 D-001…D-092 里还活着的 8 条判定标准写下来。这次它会进 git。

---

## 附录 · 复现命令

```bash
# 全量历史
git log local/full-history --oneline | wc -l          # 397
# 建了又删
comm -12 <(git log local/full-history --diff-filter=A --name-only --format= | sort -u) \
         <(git log local/full-history --diff-filter=D --name-only --format= | sort -u) \
  | comm -23 - <(git ls-tree -r --name-only HEAD | sort -u) | wc -l   # 736
# 大删除
git log HEAD --diff-filter=D --format='%h %ad %s' --date=short --shortstat
# 决策台账（最后一次入库的版本，到 D-034 为止）
git show '018a4ee^:docs/jagent-v8-deviations.md' | grep '^| \*\*D-'
# 死符号
grep -rn '\bAdvice\b' src/jagent/pes --include='*.py' | grep -v contracts.py
```
