<div align="center">

# JAgent

**可交付的本地自托管 API 测试平台（Apidog BYO-LLM）与 AIOps 运维平台（AegisOps 级）**

[![Python 3.11+](https://img.shields.io/badge/Python-3.11%2B-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![FastAPI](https://img.shields.io/badge/FastAPI-PES%20Control%20Plane-009688?logo=fastapi&logoColor=white)](https://fastapi.tiangolo.com/)
[![React 19](https://img.shields.io/badge/React-19%20%2B%20TypeScript-61DAFB?logo=react&logoColor=black)](https://react.dev/)
[![Property Tested](https://img.shields.io/badge/Hypothesis-Formal%20Invariants-orange)](docs/invariants-proof.md)
[![License](https://img.shields.io/badge/License-MIT-green)](LICENSE)

打开即用自然语言 AI 对话调度全站能力：服务部署、探活巡检、OpenAPI 全链路接口测试、故障根因调查与受控自愈、工作区文件读写与动态 MCP 外部工具编排。

[快速开始](#快速开始) · [架构全景](#架构全景) · [核心能力](#核心能力) · [性能与形式化不变量](#工程硬实力性能与形式化不变量) · [页面导览](#页面导览)

</div>

---

## 为什么选择 JAgent？

传统工具往往将 **AI 对话**、**API 测试** 与 **AIOps 运维** 割裂在多个孤岛中：测完接口还要手动切去命令行部署，服务挂了还要人工翻日志、拼 curl。JAgent 将三者收敛为同一套**确定性控制面**：

- **自然语言直达全站能力**：首页即通用 AI 对话，支持多轮会话自动命名、有界工具编排、工作区文件读写与动态 MCP 外部工具调用。
- **读无害，写必审（Read-Only In, Validated Out）**：健康探活、日志采集、契约比对、只读文件查看等操作直接放行；部署、重启、停止、数据重置以及 `POST/PUT/PATCH/DELETE` 写接口强制经过风险分级审批门禁（`ApprovalGate`），可在聊天流或对应业务页内联审批。
- **执行期零模型幻觉**：BYO-LLM 只负责「对话调度、用例生成、合规建议、故障根因推理与自愈提案起草」；真正落到宿主机的部署命令与 HTTP 流量全部由版本化 `Runbook` 与确定性 `ApiStudioRunner` 执行。
- **双核实时联动**：部署完成自动探活并关联 API 验真项目；API 验真结果实时回传运维中心信号流（`SignalEvent`），触发故障调查与契约漂移预警。

---

## 架构全景

```mermaid
flowchart LR
    UI["AI 对话 (/) / 工作台 (/workbench) / 运维中心 / API 验真 / 观测与上下文 (React 19)"] --> API["FastAPI 控制面"]

    subgraph Copilot["自然语言调度与上下文管理"]
        CHAT["AI Copilot 有界 ReAct 编排引擎"]
        CTX["上下文装配 / 前缀缓存 / 非破坏性压缩"]
        FS["受控工作区文件工具 (fs_list / fs_read / fs_write)"]
        MCP["动态 MCP 外部工具桥接 (并发发现)"]
    end

    subgraph AIOps["AegisOps 双引擎运维中心"]
        SVC["服务目录 (Service Registry)"]
        RB["确定性 Runbook 引擎<br/>(LOW 自动 / MEDIUM·HIGH 审批)"]
        INC["非确定性故障调查引擎<br/>(并行采集 + 证据时间线 + 根因排序)"]
        MON["前瞻巡检 & OpenAPI 漂移检测"]
    end

    subgraph Studio["Apidog BYO-LLM API 验真中心"]
        LLM["BYO-LLM 模型中心<br/>(OpenAI / Claude / Gemini / DeepSeek / Ollama)"]
        SPEC["OpenAPI 3.0 解析 & 合规审计"]
        GEN["4 维用例 & 业务链路生成"]
        RUN["Plan-as-Contract 受控执行<br/>(多角色 JWT / 路径替换 / Fork 分叉)"]
    end

    subgraph Infra["底座与双运行时"]
        RT1["Docker Compose Adapter"]
        RT2["Local Process Adapter"]
        LEDGER["EventStore (SQLite 哈希链防篡改)"]
        CRED["CredentialStore (服务端注入与脱敏)"]
    end

    API --> Copilot
    API --> AIOps
    API --> Studio
    CHAT --> CTX
    CHAT --> FS
    CHAT --> MCP
    CHAT --> AIOps
    CHAT --> Studio
    RB --> RT1
    RB --> RT2
    RUN -->|回传 api_test 信号| MON
    RB --> LEDGER
    RUN --> LEDGER
    RUN --> CRED
```

---

## 核心能力

### 1. 自然语言 AI 对话与上下文管理（`/`）
- **通用对话体验**：左侧轻量会话列表（首条消息自动提炼任务标题、支持新建与删除），右侧居中对话流与圆角底部输入框；业务工具调用收敛为紧凑可折叠条，高危写操作内联弹出批准/拒绝。
- **受控文件与动态 MCP 工具**：内置 `fs_list`、`fs_read`、`fs_write`（严格限制在工作区安全路径内，拦截 `../`、`.git` 与 `.env`），并实时并发拉取「工具与凭据」中已启用的 MCP 外部工具。
- **自然语言全控台**：对话可直接登记/修改/启动服务、查看并审批 Runbook 执行；管理 MCP 环境与凭据、增删改并切换 BYO-LLM 提供方；读取/修改/删除 API 项目、用例、运行记录与报告。服务未注册时会先通过 `ops_register_service` 登记再启动；一句话导入 OpenAPI 并生成、保存、执行用例可直接调用高层工具 `studio_onboard_and_run`（`generate_flow=true` 可追加业务链路用例）。观测与只读能力也全部可问：工作台聚合、活动账本、统一运行账本（列表/详情/Console/校验/导出）、平台日志游标、产物文本读取，以及上下文与 Copilot 会话查询。
- **对话内人工审批**：高风险操作统一返回 `status=awaiting_approval`；只有用户当前消息明确回复「批准」或「拒绝」时，引擎才放行 `ops_decide_execution` / `studio_decide_run`，模型不能自行批准；工具参数中的密钥字段在日志与前端 trace 中脱敏。
- **按需工具加载 / 钩子 / 证据**：每轮只向模型暴露与当前任务相关的工具子集，需要更多能力时用 `tool_search` 搜索（结果下一步自动加载）或 `tool_load` 显式加载；未加载的工具调用会被引擎拦截。注册表支持全局/单工具的 pre_hooks（可拦截、改写参数）与 post_hooks（可观察、改写结果），钩子异常 fail-closed。每次真实执行生成服务端 `executed` 与 `evidence`（call_id / args_digest / result_digest）回执；Stop Guard 对无工具证据的操作/状态声明标记 grounded=false。
- **上下文装配与非破坏性压缩**：稳定 system 指令与运行时事实分离（时间/cwd/MCP 状态以追加式 user 快照进入历史，不反复改写系统前缀）；工具调用与结果进入持久派生历史；压缩用 user 检查点替换旧区间，只有摘要确实更短才提交，无摘要模型时保持原历史不动；展示与自动触发共用完整请求预算（system + 工具 schema + 历史，按 `contextWindow × ratio − 输出预留` 计算阈值，可用 `JAGENT_CONTEXT_*` 环境变量配置）。全量会话事件追加写入 JSONL 日志，支持按阈值自动压缩或一键执行「压缩历史」。

### 2. 全业务工作台（`/workbench`）
- 集中聚合展示 **AI 对话与上下文**、**运维中心**、**API 验真**、**运行观测与评测** 四大域的实时统计指标，并提供直达各列表页的入口。

### 3. AIOps 运维中心（`/ops`）
- **服务目录与双运行时**：统一纳管微服务工作区、健康检查 URL、OpenAPI Schema 地址与 SLA 延迟阈值；原生支持 **Docker Compose** 与 **本地进程（`local_process`）** 两种受控运行时，工作区路径严格防穿越校验。
- **确定性 Runbook 引擎**：内置 7 个版本化运维 Runbook（`health_check`、`collect_logs`、`deploy_compose`、`restart_service`、`stop_service`、`reset_compose`、`exec_container_cmd`），支持白名单维护命令与风险分级审批（展示影响面与回滚路径）。
- **非确定性故障调查引擎（Incident）**：并行采集容器状态、容器日志、HTTP 探针，叠加历史 Runbook 与 API 测试信号组装 **证据时间线（Evidence Timeline）**，由 BYO-LLM 输出置信度排序的根因假设、影响面评估与自愈提案（无模型时显式降级启发式规则）。
- **前瞻巡检与契约漂移**：检测延迟 SLA 退化趋势，实时比对线上 `/api/schema/` 与关联 API 项目基线契约。

### 4. API 验真中心（`/api-studio`）
- **BYO-LLM 模型中心**：自由接入 OpenAI、Anthropic、Gemini、DeepSeek、Ollama 或任意 OpenAI 兼容端点，密钥服务端脱敏存储，支持一键探活与运行时热切换。
- **OpenAPI 契约工程**：支持 URL / 本地文件 / 文本导入 OpenAPI 3.0 与 Swagger 2.0，自动执行文档合规审计并输出架构改进建议。
- **4 维用例与全链路编排**：自动生成正向、负向、边界、安全用例与端到端业务链路；内置多角色 JWT 提取与 Header 覆盖、动态占位符（`{{$uuid}}`、`{{$random_email}}`、`{{$idempotency_key}}`）、OpenAPI `{id}` 路径参数自动填充与 `skip_auth` 越权测试。
- **Plan-as-Contract 受控执行**：写操作强门禁、单步改参分叉重跑（Fork）、AI 失败诊断与 Markdown 发版验真报告一键导出。

---

## 工程硬实力：性能与形式化不变量

- **写穿缓存与并行遥测（实测基准 `uv run python scripts/bench_perf.py`）**：
  - `OpsStore` 2,000 次读取：`2019.04ms` → `1.53ms`（**1315.8x 提速**）
  - `ApiProjectStore` 2,000 次读取：`1665.56ms` → `2.49ms`（**670.0x 提速**）
  - `Incident._collect_timeline`（3×50ms I/O）：`150.00ms` → `55.82ms`（**2.69x 提速**）
- **全量后端接口 E2E 与 Hypothesis 属性测试**：
  - `tests/v9/test_all_endpoints_e2e.py` 覆盖全部非流式注册 HTTP 接口并校验 100% 路由命中。
  - `tests/v9/test_property_invariants.py` 使用 **Hypothesis** 固化核心隐式不变量与历史 Bug 回归（写审批门禁不可绕过、执行计划与环依赖安全、路径防穿越与 `.env` 拦截、未知工具 Fail-Closed、上下文追加写与字面量模板安全、凭据零明文泄漏等），详见 [隐式不变量形式化证明与反例分析](docs/invariants-proof.md)。

---

## 快速开始

### 前置要求
- Python 3.11+、[uv](https://docs.astral.sh/uv/)
- Node.js 18+
- Docker Desktop（可选，无 Docker 时可直接使用「本地进程」模式）

### 方式一：本地一键启动（推荐）

```bash
# 1. 安装后端与前端依赖
uv sync
uv pip install -e . --no-deps
npm --prefix ui-admin install

# 2. 可选：配置默认模型密钥（也可启动后在界面 BYO-LLM 中配置）
cp .env.example .env
```

- **Windows（PowerShell）**：
  ```powershell
  .\scripts\start_local.ps1
  ```
- **macOS / Linux**：
  ```bash
  ./scripts/start_local.sh
  ```

启动后访问：**http://127.0.0.1:5273/** （后端同时提供静态页面服务：**http://127.0.0.1:8021/**）。

### 快速上手
1. 打开 **AI 对话 (`/`)**，直接用自然语言查看纳管服务、API 项目、工作区文件或触发巡检/审计（各业务页顶部均附带可折叠使用说明卡片）。
2. 在 **工作台 (`/workbench`)** 查看全站聚合统计并按需跳转对应列表页。
3. 在 **工具与凭据 (`/environments`)** 配置 BYO-LLM、凭据与外部 MCP 服务，查看全部已注册能力。

### 方式二：Docker Compose

```bash
cp .env.example .env
docker compose up -d --build
# 访问 http://127.0.0.1:8021/
```

---

## 页面导览

| 页面 | 路径 | 功能说明 |
|---|---|---|
| **AI 对话** | `/` | 通用多轮对话首页、自动任务命名、业务工具调用与审批、历史上下文压缩 |
| **工作台** | `/workbench` | AI 对话、上下文管理、运维中心、API 验真与运行观测的全业务聚合入口 |
| **运维中心** | `/ops` | 服务目录与巡检、契约漂移检测、Runbook 分级审批执行、Incident 证据时间线与根因调查 |
| **API 验真** | `/api-studio` | BYO-LLM 模型中心、OpenAPI 导入与合规审计、AI 用例工坊、受控执行与报告导出 |
| **执行记录** | `/runs` | 跨 Runbook 与 API 验真的 EventStore 哈希链事件账本回放 |
| **观测与上下文** | `/analytics` | 真实运行账本统计（完成率、耗时趋势、失败归因）与会话上下文构成管理 |
| **工具与凭据** | `/environments` | 管理外部 MCP 连接、查看全量可用工具（业务/文件/MCP）与共享凭据库 |
| **运行日志** | `/logs` | 实时查看服务端运行日志流（SSE） |
| **设置** | `/settings` | 外观主题与系统信息 |

---

## 质量门禁与验证脚本

仓库 `.pre-commit-config.yaml` 强制执行以下全部门禁：

```bash
uv run ruff check src tests scripts           # 代码风格与 Lint
uv run ruff format --check src/jagent         # 格式化校验
uv run mypy src/jagent                        # 静态类型检查
uv run python scripts/check_craftsmanship.py  # AST 复杂度与工程整洁度守卫
uv run pytest -q tests                        # 离线单元 + 全接口 E2E + Hypothesis 属性测试
```

端到端实测与性能基准脚本：

```bash
uv run python scripts/verify_store_e2e.py     # 一键验证被测项目部署、26 接口测试与 AIOps 闭环
uv run python scripts/bench_perf.py           # 运行写穿缓存与并发遥测性能基准测试
```

---

## 安全边界

- **本地单用户定位**：默认仅监听 `127.0.0.1`，不内置多租户与公网登录鉴权，请勿直接暴露至公网。
- **工作区与凭据隔离**：文件工具严格限制在当前工作区安全路径内（禁止穿越及读取 `.git` / `.env`）；共享凭据与 LLM API Key 仅在服务端内存解析注入，前端展示与事件账本统一脱敏为 `***`。
