# JAgent

**本地自托管的确定性智能体工作台** —— 一句话触发单轮执行或多轮自主任务，结合可插拔 MCP 生态、沙箱代码执行与人工审批门禁，让 Agent 跑得稳、看得清、可回放。

> 单用户本地运行，默认仅监听 `127.0.0.1`。暂无登录鉴权与多租户隔离，请勿直接暴露至公网。

---

## 核心特性

- **可控可回放（PES 三段式）**：规划（Plan）→ 确定性执行（Execute）→ 收口（Summarize）分离，执行期零模型幻觉，不可逆操作自动挂起等待人工审批，全流程事件落盘可回放。
- **统一工作台（单轮 + 多轮合一）**：同一界面切换「单轮对话」与「多轮任务」，实时 SSE 阶段/步骤进度与流式 Markdown 渲染，多轮任务完成后可在同一工作区无缝续聊追问。
- **MCP 生态与共享凭据库**：原生支持 Streamable HTTP MCP 热插拔与连通性测试；集中管理 `Bearer` / `Header` / `Query` / `Basic` 与 `.env` 变量引用，内置接入 Exa 搜索、Context7 文档、DeepWiki、同花顺、Apifox 与 `ego-lite` 浏览器自动化。
- **接口测试与沙箱工具链**：内置 `apifox.export_folder`（递归目录导出）、`http.probe`（只读探活）、`code_runner`（隔离沙箱写代码并同步回工作区）与 `test.run_pytest`（安全注入凭据并输出逐条用例报告）。

---

## 快速开始

### 方式一：本地一键启动（推荐）

前置要求：Python 3.11+、[uv](https://docs.astral.sh/uv/)、Node.js 18+、Git（Windows 需带 Git Bash）。

```bash
# 1. 安装依赖并配置密钥
uv sync
uv pip install -e . --no-deps
cp .env.example .env   # 填入 LLM_BASE_URL / LLM_API_KEY / LLM_MODEL_NAME
```

- **Windows（PowerShell）**：
  ```powershell
  .\scripts\start_local.ps1          # 启动后端 (8021) + 前端工作台 (5273)
  .\scripts\start_local.ps1 -WithEgo # 额外拉起 ego-lite 浏览器 MCP (8932)
  ```
- **macOS / Linux**：
  ```bash
  ./scripts/start_local.sh
  ```

启动后访问：**http://127.0.0.1:5273/**

### 方式二：Docker Compose（仅本机回环访问）

```bash
cp .env.example .env   # 填入模型密钥
docker compose up -d --build
```

启动后访问：**http://127.0.0.1:8021/**（数据持久化在 `./data`）。

---

## 典型使用场景

1. **接口自动化测试**：在「工具与 MCP → 凭据管理」配好 Apifox Token 与被测环境凭据 → 工作台一句话递归导出接口文档 → `http.probe` 探活 → `code_runner` 生成 `pytest` 用例 → `test.run_pytest` 执行并产出测试报告。
2. **跨源投研与数据分析**：结合同花顺 MCP + Exa 搜索 + `code_runner` 编写 Python 计算与可视化报告，自动落盘至当前会话工作区，随时追问读取全文。
3. **浏览器自动化**：通过 `ego-lite` MCP 在隔离浏览器空间中完成网页检索、表单操作与页面核验。
4. **零代码扩展能力**：复制 [examples/providers/sample-api-health/capabilities.toml](examples/providers/sample-api-health/capabilities.toml) 到 `data/pes/providers/<name>/capabilities.toml` 即可挂载新能力。

---

## 工作台导览

| 页面 | 路径 | 功能说明 |
|---|---|---|
| **工作台** | `/` | 单轮对话 / 多轮任务合一入口，实时 SSE 进度、流式 Markdown、内联文件展示与人工审批 |
| **执行记录** | `/runs` | 跨会话查看每次运行的三段阶段环、步骤详情、控制面修订与证据核验 |
| **观测与评测** | `/analytics` | 运行通过率、Token/耗时趋势、K 线图统计与评测集基线对比 |
| **工具与 MCP** | `/environments` | 管理 MCP 连接（启用/停用/编辑/测试）、浏览全部可用能力、维护共享凭据库 |
| **运行日志** | `/logs` | 实时查看服务端运行日志流 |
| **设置** | `/settings` | 外观主题与系统健康状态 |

---

## 安全边界

- **人工确认门禁**：`fs.delete`、`shell.exec`、`subagent.code_runner`、`test.run_pytest` 等不可逆或写代码操作默认挂起等待确认。
- **凭据脱敏**：共享凭据与 `.env` 密钥仅在服务端解析注入，前端与事件日志统一脱敏为 `***`。
- **本地单用户**：不内置多租户、鉴权与容器级网络隔离，仅用于本地或受信任内网。

---

## 进阶文档

想了解 PES 内核架构、开发规范、门禁测试或项目待办，请参阅：

- [架构与实施规格](docs/jagent-pes-v2-architecture.md)
- [待办清单与演进记录](docs/jagent-open-work.md)
- [文档中心索引](docs/README.md)
- [贡献与开发门禁指南](CONTRIBUTING.md)
