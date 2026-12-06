# JAgent

**一个跑在你自己机器上的单用户 Agent Harness，附带一套离线评测工具。**

它做一件事：你说一句话，它拆成可确认的步骤，调工具执行，然后把每一步发生了什么、
证据在哪里如实记下来。它不替你判断"做得对不对"。

这个仓库同时是一个**用来学习和评测 Agent 的实验场**：事件账本、工具层、审批、沙箱、
预算、可观测投影、任务集与指标都在这里，可以拿来跑实验、做对照、读实现。

> 单用户、本地运行，默认只监听 `127.0.0.1`，没有鉴权。不要把服务直接暴露到公网。

## 它是什么，不是什么

**是**：

- 一个 append-only 事件账本驱动的执行内核：状态是 fold 出来的，重放零模型调用；
- 一个工具层：文件、shell、HTTP、MCP、知识档案读取；
- 一套安全边界：不可逆操作要人点头（一次性 token）、shell 沙箱、预算与取消；
- 一套可观测性：事实块、时间线、运行控制台、证据包、审计视图；
- 一个评测台：任务集、checks、四维指标、pass^k、对照报告。

**不是**：

- 不是多用户平台，没有账号、角色、租户；
- 不是"自动判定对错"的系统：**执行完成 ≠ 通过**，语义是否符合意图由人判断；
- 不是生产级 Agent 服务：并发多会话未做端到端验证，串行使用安全。

## 快速开始

前置：Python 3.11、[uv](https://docs.astral.sh/uv/)、Git。Windows 上还需要 Git for Windows
自带的 bash（shell 工具统一经它执行）。只有自行构建前端时才需要 Node 18+。

```bash
uv sync
cp .env.example .env      # 填 LLM_BASE_URL / LLM_API_KEY / LLM_MODEL_NAME；不填也能启动（模板模式）
uv run python -m jagent.api
```

浏览器打开 <http://127.0.0.1:8021>。

不配置模型时以**模板模式**运行：简单请求照常处理，复杂请求会诚实地说拆不出来，不会假装成功。

前端开发（可选）：

```bash
cd ui-admin
npm install
npm run dev        # http://127.0.0.1:5273，/api 代理到 8021
```

## 一次运行长什么样

```text
你：运行 python -c "print(6*7)"，把输出告诉我
JAgent：这一步会执行命令，确认继续吗？        [确认] [先不做]
你：确认
JAgent：执行完成：1/1 步；1 步有合同证据。
        事实：命令执行成功，输出 42。
        解读：结果是 42。
```

回答分两块：

- **事实块**（代码写）：每步用了什么工具、结果、成败、错误原因、耗时、产物引用。
  模型不可用时事实块也一定在。
- **解读**（模型写）：对事实的说明，不参与判定，也没有校验——请对照事实块自行判断。

运行详情里可以看：过程（步骤与事件）、证据（合同对账）、导出（一页结论 + 证据包）。

## 核心概念

| 概念 | 约定 |
|---|---|
| 事件是真相 | append-only；终态不可改写；状态是 fold；回放零模型调用 |
| 模型只起草 | 模型产出计划与解读；事实块、验证、终态由代码写 |
| 执行完成 ≠ 通过 | `run.completed` 只表示跑完（D-062）；步级验证只有 `contract` / `execution_only` |
| 验证只认合同 | 只求值工具声明的后置条件；没有 `verify.expr`、不做弱断言 |
| 人是闸门 | 不可逆操作挂起等确认；拒绝/取消都落事件，真的停 |
| 旋钮是数据 | prompt / 预算 / 高危清单在 `jagent/config/`；`run.started` 记 git commit 与 config hash |
| 单用户本地 | 不加 tenant、不加角色矩阵；`127.0.0.1` 默认绑定 |

## 评测

评测是纯派生投影，不写事件、不调模型。核心在 `jagent/evaluation.py`：

- 任务集：`jagent/config/eval/tasks.toml`（进 config hash，任务集版本随 run 指纹落账）
- 能力：任务校验、checks、四维指标、pass^k、两份报告的对照
- 指标：质量（checks / pass^k）、成本（tokens）、过程（模型调用 / 轮次 / 步数）、时间（wall clock）
- pass^k：连续 k 次全部通过才算通过，用来暴露"碰巧对一次"

开源快照不包含本地的评测命令行入口（属于本地工具链）。接自己的 runner 时，
直接调用 `jagent.evaluation` 的投影函数即可；指标与判定口径以该模块为准。

## 仓库地图

```text
jagent/
├─ contracts.py        类型、事件词表、Budget（唯一真源）
├─ ports.py            ModelPort / Router / Planner / Proposer / Repairer 协议
├─ config.py + config/ prompt / budget / protect / eval / mcp.toml
├─ evidence.py         evidence_requires 对账（中立投影）
├─ metrics.py          会话/运行/汇总指标（纯派生）
├─ audit.py            声称 vs 证据（纯派生）
├─ evaluation.py       任务集、checks、四维指标、pass^k、对照（纯派生）
├─ timeline.py         run 时间线（纯派生）
├─ flow.py + console.py 运行台投影（纯派生）
├─ conversation.py     会话消息投影
├─ harness/            事件库、fold、状态机、Writer、产物、执行器、验证、审批、沙箱、预算
├─ agent/              router / clarify / planner / delivery / model
├─ app/                session（turn 驱动）+ runner（执行环）
└─ api/                create_app + __main__（本地服务 :8021）
ui-admin/              前端：对话、运行详情、被测系统、知识档案、技能、日志、设置
tests/                 全量离线测试（见 tests/README.md）
```

## 门禁

```bash
uv run pytest tests -q
uv run ruff check jagent tests
uv run mypy jagent
cd ui-admin && npm run build
```

真实模型冒烟测试默认不跑（花钱、受网络影响）：

```bash
uv run pytest -m llm tests/e2e_live -s
```

## 安全与边界

- 不可逆操作要人点头；没有命令能偷偷执行，取消和拒绝都是真的停；
- 沙箱防误操作、不防恶意：解释器参数之类绕过挡不住，进程级隔离仍在路线图上；
- 凭据只在服务端数据根，界面永远显示掩码；导出前按规则脱敏（机械规则外的残留由使用方评估）；
- 事实块只保证如实反映事件与观测，不保证观测本身是真值；模型解读可能出错；
- 单用户本地：没有鉴权、限流与多租户；不要把服务暴露到公网。

## 配置

复制 `.env.example` 为 `.env` 后按需填写。要点：

- `LLM_BASE_URL / LLM_API_KEY / LLM_MODEL_NAME`（或 `JAGENT_LLM_*` 前缀）：OpenAI 兼容端点；
- `JAGENT_DATA_DIR`：事件库、产物、工作区、记忆的存放位置（默认 `data/v8_http`）；
- `JAGENT_HOST / JAGENT_PORT`：绑定地址与端口（默认 `127.0.0.1:8021`）；
- MCP 服务清单在 `jagent/config/mcp.toml`。

## 贡献

见 [CONTRIBUTING.md](CONTRIBUTING.md)。多会话/多 Agent 并行开发时，一个会话一个
`git worktree`、一份 `JAGENT_DATA_DIR`、一个端口，避免共享工作区互相覆盖。

## 许可

[MIT](LICENSE)
