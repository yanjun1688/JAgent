# JAgent

**本地单用户 Agent Harness：一句话 → 可确认的计划 → 工具执行 → 可回放的证据。**
附带一套纯投影的离线评测工具，用来比较不同模型、不同策略在相同任务集上的表现。

> 单用户、本地运行，默认只监听 `127.0.0.1`，没有鉴权。不要把服务直接暴露到公网。

## 为什么做这个

多数 Agent 演示能跑通，但很难回答三个问题：

- 这一步**为什么**算成功？
- 失败时，**证据**在哪？
- 换一个模型或策略，**结果会怎样**？

JAgent 把这三件事做成工程约束：事件账本记录真相，工具合同定义"什么算验证"，
评测投影让"换一个模型会怎样"变成可复现的实验，而不是感觉。

## 能做什么

- **多步任务**：读写文件、运行 shell、调用 HTTP 接口、接入 MCP 服务、读取知识档案；
- **人在回路**：不可逆操作挂起等人确认，一次性 token 批准；拒绝与取消都落事件、真的停；
- **可观察**：每步的事实块、证据对账、时间线、运行详情与一页导出；
- **可评测**：任务集、checks、四维指标、pass^k、两份报告的对照。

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

前端开发：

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

- **事实块**（代码写）：用了什么工具、结果、成败、错误原因、耗时、产物引用。
  模型不可用时事实块也一定在。
- **解读**（模型写）：对事实的说明，不参与判定，也没有校验——请对照事实块自行判断。

运行详情提供 **结论 / 证据 / 过程 / 导出** 四个只读视图。

## 设计原则

| 原则 | 含义 |
|---|---|
| 事件是真相 | append-only 事件账本；状态由 fold 得出；重放零模型调用 |
| 模型只起草 | 模型产出计划与解读；事实块、验证、终态由代码写 |
| 执行完成 ≠ 通过 | `run.completed` 只表示跑完；步级验证只有 `contract` / `execution_only` |
| 验证只认合同 | 只求值工具声明的后置条件；不做弱断言、不做语义钩子 |
| 人是闸门 | 不可逆操作挂起等确认；拒绝与取消都落事件 |
| 旋钮是数据 | prompt / 预算 / 高危清单外置在配置目录；运行指纹记录 commit 与配置 hash |
| 单用户本地 | 不加 tenant、不加角色矩阵；默认只绑定 `127.0.0.1` |

## 评测

评测是**纯派生投影**：不写事件、不调模型，只读已有运行结果。

- 任务集：`jagent/config/eval/tasks.toml`（进 config hash，任务集版本随运行指纹落账）
- 能力：任务校验、checks、四维指标（质量 / 成本 / 过程 / 时间）、pass^k、报告对照
- pass^k：连续 k 次全部通过才算通过，用来暴露"碰巧对一次"

评测入口刻意做成库而不是固定 CLI：调用 `jagent.evaluation` 的投影函数即可接入你自己的
runner，避免把评测绑死在某一个命令行工具上。指标与判定口径以该模块为准。

## 仓库结构

```text
jagent/
├─ contracts.py        类型、事件词表、Budget（唯一真源）
├─ ports.py            ModelPort / Router / Planner / Proposer / Repairer 协议
├─ config.py + config/ prompt / budget / protect / eval / mcp.toml
├─ evidence.py         证据对账（中立投影）
├─ metrics.py          会话 / 运行 / 汇总指标（纯派生）
├─ audit.py            声称 vs 证据（纯派生）
├─ evaluation.py       任务集、checks、四维指标、pass^k、对照（纯派生）
├─ timeline.py         run 时间线（纯派生）
├─ flow.py + console.py 运行台投影（纯派生）
├─ conversation.py     会话消息投影
├─ harness/            事件库、fold、状态机、Writer、产物、执行器、验证、审批、沙箱、预算
├─ agent/              router / clarify / planner / delivery / model
├─ app/                session（turn 驱动）+ runner（执行环）
└─ api/                create_app + __main__（本地服务 :8021）

ui-admin/              当前前端：对话、运行详情、被测系统、知识档案、技能、日志、设置
ui/                    早期控制台（历史保留，不随新功能更新）
tests/                 全量离线测试
deploy/                部署相关脚本
```

## 测试与门禁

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

## 安全边界

- 不可逆操作要人点头；没有命令能偷偷执行，取消和拒绝都是真的停；
- 沙箱防误操作、不防恶意：解释器参数之类绕过挡不住，进程级隔离仍在路线图上；
- 凭据只在服务端数据目录，界面永远显示掩码；导出前按规则脱敏；
- 事实块只保证如实反映事件与观测，不保证观测本身是真值；模型解读可能出错；
- 单用户本地：没有鉴权、限流与多租户；不要把服务暴露到公网。

## 配置

复制 `.env.example` 为 `.env` 后按需填写。要点：

- `LLM_BASE_URL / LLM_API_KEY / LLM_MODEL_NAME`（或 `JAGENT_LLM_*` 前缀）：OpenAI 兼容端点；
- `JAGENT_DATA_DIR`：事件库、产物、工作区、记忆的存放位置；
- `JAGENT_HOST / JAGENT_PORT`：绑定地址与端口（默认 `127.0.0.1:8021`）；
- MCP 服务清单在 `jagent/config/mcp.toml`。

## 贡献

见 [CONTRIBUTING.md](CONTRIBUTING.md)。多个 Agent 会话并行开发时，一个会话一个
`git worktree`、一份数据目录、一个端口，避免共享工作区互相覆盖。

## 许可

[MIT](LICENSE)
