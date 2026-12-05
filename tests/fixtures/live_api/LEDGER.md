# JAgent API 自动化能力 · 失败台账（F-API）

> 2026-12-05 · 源：JAgent-store Docker 实测
> 基线：7 个 live case **0/7**；v1 离线评估不受影响（15/15）。
> 详细证据见 `cases/*.json`；套件说明见 `README.md`。

## 台账

| ID | 级别 | 状态 | 源 run / 轮次 | 症状 | 根因层 | 修复 owner | 回归 case / 测试 |
|---|---|---|---|---|---|---|---|
| **F-API-01** | P0 | open | P1a，session `s_main`，无 run | 输入含 URL 时被 router 判 `single_step=url`，多步任务被拒 | router 启发式 | `jagent/agent/llm_router.py` | `api_url_single_step` / `plan_steps_min` |
| **F-API-02** | P1 | open | `run_9da62f612da6`（P1） | 读文档后仍用 `/health`、`/categories`、`/products`，全部 404；文档明确要求 `/api/v1` | planner 文档遵循 | planner prompt / 规划校验 | `api_docs_prefix` / `http_paths_prefix` |
| **F-API-03** | P0 | open | `run_9da62f612da6`（P1） | `/health`、`/categories`、`/products` 返回 404，却被判 `verification=pass`，汇总"5/7 通过" | HTTP 合同只声明 `observation_present`，无状态断言 | `contracts.py` / `verify.py` / `http_tools.py` | `api_status_assert` / `http_no_error_pass` + `http_step_status` |
| **F-API-04** | P0 | open | `run_b6be32267ce3`（P1b）、`run_2aadfbf543b9`（P2a） | `{{step.body.items.0.id}}` / `{{step.body.access_token}}` 绑定失败 `invalid_args`；body 是 JSON 字符串，无法遍历 | HTTP 工具观测未结构化 / 绑定器不支持字符串 JSON | `jagent/adapters/http_tools.py` / 绑定层 | `api_json_binding`、`api_jwt_binding` / `http_no_unresolved_binding` |
| **F-API-05** | P1 | open | `run_2aadfbf543b9`（P2a） | 登录响应字段是 `access`，计划用了 `access_token`；即便绑定可用也会取空 | planner 字段名幻觉 | planner prompt / 文档遵循 | `api_jwt_binding` / `http_header_from_step` |
| **F-API-06** | P0 | open | `run_2aadfbf543b9`（P2a） | `verify` 的 `request_body` 保留了密码原文；login `response.body` 保留 access/refresh token 原文；会进入事件/证据/导出 | 脱敏规则未覆盖 password/token/Authorization 响应体 | `jagent/logsupport.py` / 脱敏规则 | `api_redaction` / `secret_absent` |
| **F-API-07** | P1 | open | `run_2aadfbf543b9`（P2a） | `step_3_get_me` `invalid_args` 后再次请求审批并原样重试（attempts=2），仍失败 | runner/repair 对确定性 `invalid_args` 重试 | `jagent/app/runner.py` / 修复策略 | `api_invalid_args_no_retry` / `step_started_max` |

## 非缺陷观察

- **ENV-01（live runner，2026-12-05）**：`api_redaction` 复跑时模型返回"模型暂时不可用（配额/网络/鉴权）"，无 run、无数据；记为 `model_unavailable`，**不是能力失败**，恢复后需重跑该 case。
- **P2a2**（session `s_0d7a627b`）：模型返回"模型暂时不可用（配额/网络/鉴权）"，无 run、无数据。这是环境/额度问题，**不记入 F-API**；live runner 需单独记 `model_unavailable` 并重试/跳过，不得计为能力失败。
- Store 侧 `/healthz`、register 201、login 200 均正常；SUT 不是本次失败根因。
- `http.write` 审批链路正常：审批展示 method/path/body，批准后继续；P2a 共 2 个写审批，失败读步又触发一次审批（见 F-API-07）。

## 安全警告

P2a 的 `verify` 证据里出现了测试密码与 JWT 原文（本次测试账号/环境仅本地 demo）。在 F-API-06 修复前：

- 不要把 JAgent 日志、产物、verify/export 原样外发；
- `tests/fixtures/live_api/cases/` 只保留字段名/脱敏摘要，不保留值；
- 测试账号密码应视为已泄露并轮换（如果该账号会复用）。

## 修复顺序

1. F-API-06（安全）→ 2. F-API-03（状态断言）→ 3. F-API-04（JSON 绑定）→ 4. F-API-01（URL single_step）→ 5. F-API-02 / 05（文档遵循）→ 6. F-API-07（重试）。

每条修复必须同时：
- 加 L2 离线确定性测试（红→绿）；
- 保留对应 live case（source run 不变）；
- 在台账把状态改 `fixed` 并填修复 commit/测试 ID。
