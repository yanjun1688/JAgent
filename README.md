# JAgent

**PES（Planning / Execute / Summarize）三段式 Agent 后端：一句话 → 一次冻结的计划 → 确定性执行 → 收口并写回。**

> 单用户、本地运行，默认只监听 `127.0.0.1`，没有鉴权。不要把服务直接暴露到公网。

## 为什么是 PES 而不是 ReAct

ReAct 让模型在每一步决定"接下来干什么"，代价是：轮数不可控、同一输入走出不同工具路径、
线上问题无法回放。PES 把「想」和「做」在时序上分开：

```text
Planning   LLM 只拆任务（从能力矩阵里选能力、填槽位、声明依赖）   ← 1 次模型调用
Execute    框架按拓扑顺序执行，工具调用确定                        ← 0 次模型调用
Summarize  LLM 只收口结论与理由，并写回系统                        ← 1 次模型调用
```

一次请求固定 **2 次模型调用**，与任务数无关；执行阶段零模型调用（不变量 I5）。

## 快速开始

前置：Python 3.11、[uv](https://docs.astral.sh/uv/)、Git。Windows 上还需要 Git for Windows 自带的 bash。

```bash
uv sync
uv pip install -e . --no-deps     # src 布局：让 `python -m jagent.pes` 找到包
cp .env.example .env              # 填 LLM_BASE_URL / LLM_API_KEY / LLM_MODEL_NAME
python -m jagent.pes              # http://127.0.0.1:8021
```

不配置模型也能起：Planning 走规则兜底，Summarize 走模板，主链路不断。

```bash
curl -s localhost:8021/healthz
curl -s "localhost:8021/capabilities?view=planner" | head -c 400
curl -s -X POST localhost:8021/requests -H 'content-type: application/json' \
     -d '{"text":"在 workspace 新建 demo.txt 写入 hello，然后删除它"}'
```

## 一次请求长什么样

```text
1:run.started → 2:context.created → 3:stage.started{planning} → 4:model.called
→ 5:plan.proposed → 6:plan.frozen → 7:stage.finished{planning}
→ 8:stage.started{executing} → 9:step.started(t1) → 10:artifact.written
→ 11:step.finished → 12:step.verified
→ 13:approval.requested(t2 删除) → 14:run.suspended          ← 不可逆操作挂起
→ 15:approval.received → 16:approval.resolved → 17:run.resumed
→ 18:step.started(t2) → 19:artifact.written → 20:step.finished → 21:step.verified
→ 22:stage.finished{executing}
→ 23:stage.started{summarizing} → 24:model.called → 25:summary.rendered
→ 26:writeback.committed → 27:stage.finished{summarizing} → 28:run.completed
```

## 设计原则

| 原则 | 含义 |
|---|---|
| 事件是真相 | append-only 事件账本；状态由投影得出；重放零模型调用 |
| 计划有界 | `plan.frozen` 后最多 `max_revisions` 次 `plan.revised`；修订也落事件，所以仍可回放 |
| 模型不参与调度 | `executing` 阶段出现 `model.called` 即为缺陷（I5） |
| 验证只认合同 | 只求值工具声明的后置条件；不做弱断言、不做语义钩子 |
| 结论有源 | 摘要至少一条理由必须引用已通过的步（I9） |
| 人是闸门 | 不可逆操作挂起等确认；拒绝与取消都落事件、真的停 |
| 旋钮是数据 | prompt / 预算 / 高危清单 / 能力定义外置；运行指纹记录配置 hash |
| 单用户本地 | 不加租户与角色矩阵；默认只绑 `127.0.0.1` |

## 目录结构

```text
src/jagent/                  活代码（35 个模块）
├─ pes/                      ★ 编排层：三段式、能力矩阵、承诺策略、记忆、写回
│  ├─ pipeline.py            唯一冻结/修订计划的地方
│  ├─ planning.py            规则快路径 + 模型规划 + 6 项校验 + 冻结
│  ├─ execute.py             拓扑执行 + 审批挂起 + 阈值承诺
│  ├─ summarize.py           结论 + 理由(sourced/inferred) + 模板兜底
│  ├─ capability.py          能力矩阵（Planning 的唯一可见面）
│  ├─ providers.py           能力来源：本地工具 / MCP / 外置目录 / 子 Agent（扩展口）
│  ├─ state.py               三级记忆 + 写回（白名单）
│  ├─ projection.py          事件 → 请求视图（回放）
│  └─ wiring.py              装配 + HTTP 面
├─ harness/                  执行面：事件库、fold、Writer、执行器、验证、沙箱、注册表
├─ agent/model.py            模型适配（含 Scripted/Replay 测试替身）
├─ adapters/mcp.py           MCP 工具接入（同花顺 fuyao 等）
├─ contracts.py              类型、事件词表、Budget（唯一真源）
├─ config.py + config/       prompt / budget / protect / mcp.toml
└─ ports.py, llm_text.py, logsupport.py

tests/v9/                    验收回归（两条链路 + 不变量）
legacy/v8/                   V8 快照（停止维护、不可直接运行，见其中 README）
docs/                        历史设计文档（本地保留，不入库）
```

## 测试与门禁

```bash
pytest tests -q                 # tests/v9
ruff check src tests
mypy src/jagent
python scripts/check_craftsmanship.py
```

`legacy/` 不在 lint / 类型 / 测试范围内。

## 配置

- `LLM_BASE_URL / LLM_API_KEY / LLM_MODEL_NAME`（或 `JAGENT_LLM_*`）：OpenAI 兼容端点；
- `JAGENT_DATA_DIR`：事件库、产物、工作区、记忆的位置（默认 `data/pes`）；
- `JAGENT_HOST / JAGENT_PORT`：绑定地址与端口（默认 `127.0.0.1:8021`）；
- MCP 服务清单：`src/jagent/config/mcp.toml`，key 走 `.env` 的 `JAGENT_MCP_API_KEY`。

## 安全边界

- 不可逆操作要人点头；取消与拒绝都是真的停；
- 沙箱防误操作、不防恶意：解释器参数之类绕过挡不住；
- 凭据只在服务端数据目录，界面永远显示掩码；日志按规则脱敏；
- 事实字段由框架填，模型只产文本；但模型措辞仍可能出错，请对照事实；
- 单用户本地：没有鉴权、限流与多租户。

## 许可

[MIT](LICENSE)
