<div align="center">

# JAgent

**可交付的本地自托管 API 测试平台（Apidog BYO-LLM）与 AIOps 运维平台（AegisOps 级）**

[![Python 3.11+](https://img.shields.io/badge/Python-3.11%2B-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![FastAPI](https://img.shields.io/badge/FastAPI-PES%20Control%20Plane-009688?logo=fastapi&logoColor=white)](https://fastapi.tiangolo.com/)
[![React 19](https://img.shields.io/badge/React-19%20%2B%20TypeScript-61DAFB?logo=react&logoColor=black)](https://react.dev/)
[![Property Tested](https://img.shields.io/badge/Hypothesis-Formal%20Invariants-orange)](docs/invariants-proof.md)
[![License](https://img.shields.io/badge/License-MIT-green)](LICENSE)

一句话部署服务、探活巡检、导入 OpenAPI 自动生成全链路接口测试，并在异常发生时组装跨源证据时间线完成根因调查与受控自愈。

[快速开始](#快速开始) · [架构全景](#架构全景) · [核心能力](#核心能力) · [性能与形式化不变量](#工程硬实力性能与形式化不变量) · [工作台导览](#工作台导览)

</div>

---

## 为什么选择 JAgent？

传统工具往往将 **API 测试** 与 **AIOps 运维** 割裂在两个孤岛中：测完接口还要手动切去命令行部署，服务挂了还要人工翻日志、拼 curl。JAgent 将二者收敛为同一套**确定性控制面**：

- **读无害，写必审（Read-Only In, Validated Out）**：健康探活、日志采集、契约比对等只读操作直接放行；部署、重启、停止、数据重置以及 `POST/PUT/PATCH/DELETE` 写接口强制经过风险分级审批门禁（`ApprovalGate`）。
- **执行期零模型幻觉**：BYO-LLM 只负责「用例生成、合规建议、故障根因推理与自愈提案起草」；真正落到宿主机的部署命令与 HTTP 流量全部由版本化 `Runbook` 与确定性 `ApiStudioRunner` 执行。
- **双核实时联动**：部署完成自动探活并关联 API 验真项目；API 验真结果实时回传运维中心信号流（`SignalEvent`），触发故障调查与契约漂移预警。

---

## 架构全景

```mermaid
flowchart LR
    UI["指挥总览 / 运维中心 / API 验真 (React 19)"] --> API["FastAPI 控制面"]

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

    API --> AIOps
    API --> Studio
    RB --> RT1
    RB --> RT2
    RUN -->|回传 api_test 信号| MON
    RB --> LEDGER
    RUN --> LEDGER
    RUN --> CRED
```

---

## 核心能力

### 1. AIOps 运维中心（AegisOps 双引擎架构）
- **服务目录与双运行时**：统一纳管微服务工作区、健康检查 URL、OpenAPI Schema 地址与 SLA 延迟阈值；原生支持 **Docker Compose** 与 **本地进程（`local_process`）** 两种受控运行时，工作区路径严格防穿越校验。
- **确定性 Runbook 引擎**：内置 7 个版本化运维 Runbook（`health_check`、`collect_logs`、`deploy_compose`、`restart_service`、`stop_service`、`reset_compose`、`exec_container_cmd`），支持白名单维护命令与风险分级审批（展示影响面与回滚路径）。
- **非确定性故障调查引擎（Incident）**：使用线程池并行采集容器状态、容器日志、HTTP 探针，叠加历史 Runbook 与 API 测试信号组装 **证据时间线（Evidence Timeline）**，由 BYO-LLM 输出置信度排序的根因假设、影响面评估与自愈提案（无模型时显式降级启发式规则）。
- **前瞻巡检与契约漂移**：检测延迟 SLA 退化趋势，实时比对线上 `/api/schema/` 与关联 API 项目基线契约。

### 2. API 验真中心（Apidog BYO-LLM 级）
- **BYO-LLM 模型中心**：自由接入 OpenAI、Anthropic、Gemini、DeepSeek、Ollama 或任意 OpenAI 兼容端点，密钥服务端脱敏存储，支持一键探活与运行时热切换。
- **OpenAPI 契约工程**：支持 URL / 本地文件 / 文本导入 OpenAPI 3.0 与 Swagger 2.0，自动执行文档合规审计并输出架构改进建议。
- **4 维用例与全链路编排**：自动生成正向、负向、边界、安全用例与端到端业务链路；内置多角色 JWT 提取与 Header 覆盖、动态占位符（`{{$uuid}}`、`{{$random_email}}`、`{{$idempotency_key}}`）、OpenAPI `{id}` 路径参数自动填充与 `skip_auth` 越权测试。
- **Plan-as-Contract 受控执行**：写操作强门禁、单步改参分叉重跑（Fork）、AI 失败诊断与 Markdown 发版验真报告一键导出。

---

## 工程硬实力：性能与形式化不变量

- **极致精简、零冗余架构**：后端核心代码仅 **47 个源文件 / 9,175 行**，无多余依赖与死代码。
- **写穿缓存与并行遥测（实测基准 `uv run python scripts/bench_perf.py`）**：
  - `OpsStore` 2,000 次读取：`2019.04ms` → `1.53ms`（**1315.8x 提速**）
  - `ApiProjectStore` 2,000 次读取：`1665.56ms` → `2.49ms`（**670.0x 提速**）
  - `Incident._collect_timeline`（3×50ms I/O）：`150.00ms` → `55.82ms`（**2.69x 提速**）
- **全历史 Bug 属性测试 & 形式化不变量证明**：使用 **Hypothesis** 固化全部历史 Bug 与 10 条核心隐式不变量（写审批门禁不可绕过、执行计划完整性与环依赖安全、路径零 `{}` 残留、写穿缓存持久化等价、状态机可达性、凭据零明文泄漏等），详见 [隐式不变量形式化证明与反例分析](docs/invariants-proof.md)。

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

启动后访问工作台：**http://127.0.0.1:5273/**

### 新手 3 步体验指南
1. 打开 **总览 (`/`)**，点击 **「一键导入 JAgent Store 示例」**（自动注册示例服务与关联 API 项目）；
2. 在 **运维中心 (`/ops`) → Runbook 与审批** 选择 `deploy_compose` → 点击执行并 **批准执行**，一键拉起并探活服务；
3. 点击服务卡片 **「API 验真」** 跳转 `/api-studio` → 导入 `http://127.0.0.1:8100/api/schema/` → 生成用例并受控执行，随后可在 `/ops` 体验契约漂移检测与故障根因调查闭环。

### 方式二：Docker Compose

```bash
cp .env.example .env
docker compose up -d --build
# 访问 http://127.0.0.1:8021/
```

---

## 工作台导览

| 页面 | 路径 | 功能说明 |
|---|---|---|
| **指挥总览** | `/` | 3 步新手上手向导、一键导入示例、待审批 Runbook 快捷审批与 API 回传信号 |
| **运维中心** | `/ops` | 服务目录与巡检、契约漂移检测、Runbook 分级审批执行、Incident 证据时间线与根因调查 |
| **API 验真** | `/api-studio` | BYO-LLM 模型中心、OpenAPI 导入与合规审计、AI 用例工坊、受控执行与报告导出 |
| **执行记录** | `/runs` | 跨 Runbook 与 API 验真的 EventStore 哈希链事件账本回放 |
| **观测与评测** | `/analytics` | 运行通过率、耗时趋势与质量统计 |
| **工具与凭据** | `/environments` | 维护共享凭据库（Bearer/Header/Query/Basic）与外部集成 |
| **运行日志** | `/logs` | 实时查看服务端运行日志流 |
| **设置** | `/settings` | 外观主题与系统健康状态 |

---

## 质量门禁与验证脚本

仓库 `.pre-commit-config.yaml` 强制执行以下全部门禁：

```bash
uv run ruff check src tests scripts           # 代码风格与 Lint
uv run ruff format --check src/jagent         # 格式化校验
uv run mypy src/jagent                        # 静态类型检查
uv run python scripts/check_craftsmanship.py  # AST 复杂度与工程整洁度守卫
uv run pytest -q tests                        # 离线单元 + Hypothesis 属性测试
```

端到端实测与性能基准脚本：

```bash
uv run python scripts/verify_store_e2e.py     # 一键验证被测项目部署、26 接口测试与 AIOps 闭环
uv run python scripts/bench_perf.py           # 运行写穿缓存与并发遥测性能基准测试
```

---

## 安全边界

- **本地单用户定位**：默认仅监听 `127.0.0.1`，不内置多租户与公网登录鉴权，请勿直接暴露至公网。
- **凭据隔离**：共享凭据与 LLM API Key 仅在服务端内存解析注入，前端展示与事件账本统一脱敏为 `***`。
