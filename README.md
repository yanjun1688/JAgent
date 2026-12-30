# JAgent

**可交付的本地自托管 API 测试平台（Apidog BYO-LLM）与 AIOps 运维平台（AegisOps 级）** —— 集成 OpenAPI 智能用例生成、多角色链路验真、确定性 Runbook 运维执行、风险分级审批门禁、非确定性故障根因调查与前瞻巡检。

> 单用户本地/受信任内网运行，默认仅监听 `127.0.0.1`。

---

## 核心能力

### 1. AIOps 运维中心（AegisOps 双引擎架构）
- **服务目录（Service Registry）**：纳管 Docker Compose 微服务与 HTTP 服务，统一绑定工作区路径、健康探针、OpenAPI 契约与 SLA 阈值。
- **确定性 Runbook 引擎**：内置版本化 Runbook（`deploy_compose`、`restart_service`、`stop_service`、`health_check`、`collect_logs`、`reset_compose`、`exec_container_cmd`），强参数校验、路径白名单、风险分级（`LOW` 自动执行，`MEDIUM`/`HIGH` 强制挂起审批并展示回滚路径）。
- **非确定性故障调查引擎（Incident Investigation）**：自动聚合容器状态、容器日志、HTTP 探针、近期 Runbook 变更与 API 测试失败信号，组装**证据时间线（Evidence Timeline）**，由 BYO-LLM 输出根因排序、影响面评估、人话摘要与自愈提案（无模型时显式降级启发式规则）。
- **前瞻巡检与契约漂移（Proactive Forecasting & Drift）**：持续检测延迟退化、探活异常与线上 OpenAPI 契约漂移。

### 2. API 验真中心（Apidog BYO-LLM 级）
- **BYO-LLM 模型中心**：支持接入 OpenAI、Anthropic、Gemini、DeepSeek、Ollama 及任意 OpenAI 兼容端点，密钥服务端脱敏存储，支持连通性测试与运行时热切换。
- **OpenAPI 3.0 / Swagger 2.0 契约工程**：支持 URL / 本地文件 / 文本导入，自动执行接口文档合规审计。
- **4 维 AI 用例生成与业务链路编排**：生成正向、负向、边界、安全四类用例及跨接口业务链路；支持多角色 JWT 动态提取注入、幂等键与动态唯一数据生成。
- **Plan-as-Contract 受控执行**：写操作审批门禁、单步分叉重跑（Fork）、AI 失败诊断与交付级验证报告导出，结果自动回传运维中心信号流。

---

## 快速开始

前置要求：Python 3.11+、[uv](https://docs.astral.sh/uv/)、Node.js 18+、Docker Desktop。

```bash
uv sync
uv pip install -e . --no-deps
cp .env.example .env   # 可选：预置默认 LLM_BASE_URL / LLM_API_KEY / LLM_MODEL_NAME
```

- **Windows（PowerShell）**：
  ```powershell
  .\scripts\start_local.ps1
  ```
- **macOS / Linux**：
  ```bash
  ./scripts/start_local.sh
  ```

启动后访问：**http://127.0.0.1:5273/**

---

## 工作台导览

| 页面 | 路径 | 功能说明 |
|---|---|---|
| **总览** | `/` | 服务健康大盘、待审批 Runbook 快捷审批、活跃 Incident 与 API 验真通过率 |
| **运维中心** | `/ops` | 服务注册与巡检、契约漂移检测、Runbook 分级审批执行、Incident 证据时间线与根因调查 |
| **API 验真** | `/api-studio` | OpenAPI 导入、合规审计、BYO-LLM 用例生成、Plan-as-Contract 批量执行与 AI 诊断 |
| **执行记录** | `/runs` | 跨 Runbook 与 API 测试的确定性事件账本回放 |
| **观测与评测** | `/analytics` | 运行通过率、耗时趋势与质量统计 |
| **工具与凭据** | `/environments` | 维护共享凭据库、BYO-LLM 提供商与外部集成 |
| **运行日志** | `/logs` | 实时查看服务端运行日志流 |
| **设置** | `/settings` | 外观主题与系统健康状态 |
