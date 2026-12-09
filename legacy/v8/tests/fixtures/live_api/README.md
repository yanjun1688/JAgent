# Live API 能力评估（v2 草案）

> 这组文件沉淀 2026-12-05 对 JAgent-store 的实测失败，用来回答：
> **JAgent 换模型/改 planner/改 HTTP 工具后，API 自动化能力是变好还是变坏？**

## 为什么放在 `tests/fixtures/`，不放进 `jagent/config/`

- `config_hash` 覆盖 `jagent/config/**`；把 live 套件放进去会把 v1 离线评估（15/15）的 `config_hash` 一起改掉。
- live 套件依赖 Docker/真实模型/网络，**不能进 CI**；它和 v1 的确定性基线必须分开。
- 放这里仍受 Git 管理、可 review、可单独 hash（将来 runner 在报告里记 `live_tasks_hash`）。

## 文件

| 文件 | 作用 |
|---|---|
| `LEDGER.md` | 7 条失败台账 F-API-01…07，带 source run、根因、owner、回归 case |
| `live_api.toml` | live suite 草案（schema `live_api.tasks.v1`），含 7 个 case 和未来 check 声明 |
| `cases/*.json` | 7 个**脱敏**失败轮次摘要；不含 token/密码/真实邮箱 |
| `README.md` | 本文件：定位、schema、基线、运行方式 |

## 当前基线

- 7 个 case：**0/7 通过**（2026-12-05 手工基线，`f8162b5`，`qwen3.8-omni-flash`）。
- live runner 首次基线（2026-12-05）：**0 passed / 6 failed / 1 model_unavailable**；`api_redaction` 复跑时模型暂时不可用，无 run。
- 源 run：`run_9da62f612da6` / `run_b6be32267ce3` / `run_2aadfbf543b9`；
  P1a 无 run（source session `s_main`）。
- v1 离线评估不受影响：仍为 15/15，`config_hash` 不变。

## case schema（`live_api.case.v1`）

```json
{
  "schema": "live_api.case.v1",
  "case_id": "api_jwt_binding",
  "title": "...",
  "status": "baseline_fail",
  "severity": "P0",
  "capability_level": "L2",
  "source_runs": ["run_..."],
  "source_sessions": ["s_..."],
  "git_commit": "f8162b5",
  "model": "qwen3.8-omni-flash",
  "captured_at": "2026-12-05T15:09:30+08:00",
  "sut": "jagent_store",
  "env": "jagent_store",
  "base_url": "http://127.0.0.1:8100",
  "prompt": "...",
  "expected": {},
  "observed": {},
  "checks": ["http_header_from_step", "http_step_status"],
  "first_blocker": "tool.json_body_binding",
  "redaction": {"applied": true, "removed": ["access_token", "refresh_token", "password"]},
  "notes": []
}
```

**硬约束**：
- 不写真实 token、密码、邮箱、Authorization 值；用 `<placeholder>`。
- `source_runs`/`source_sessions` 只作追溯；不参与判定。
- case 的 `checks` 只写**不变量**，不写模型散文或精确步骤 id（步骤 id 由模型生成，runner 按 path/tool 选择）。

## live_api.toml 的 check 声明（已实现）

| kind | 用途 | 状态 |
|---|---|---|
| `plan_steps_min` | 多步意图至少 N 步 | 已实现 |
| `http_paths_prefix` | 业务路径必须带 `/api/v1`（health 例外） | 已实现 |
| `http_step_status` | 按 path 选步骤，断言 HTTP 状态 | 已实现 |
| `http_no_error_pass` | 4xx/5xx 不能 `verification=pass` | 已实现 |
| `http_no_unresolved_binding` | 参数里不能残留 `{{...}}` | 已实现 |
| `http_header_from_step` | 下游 header 来自上游 JSON 字段（如 `access`） | 已实现 |
| `secret_absent` | 事件/证据/导出无 password/token/JWT | 已实现 |
| `event_count` / `run_verdict` / `step_started_max` | 复用 v1 | 已有 |

> live runner 对已有 kind 增加 **path 选择器**（例如 `step_started_max` 用
> `path_contains` 定位步骤），v1 的 `step_id` 形式保持兼容；`${unique_email}` /
> `${test_password}` 由 runner 在执行时替换，仓库里不存真实值。

`live_api.toml` 由本地 runner 读取；`jagent.evaluation.load_tasks` 只认 v1 的 `eval.tasks.v1`，不会自动加载它。新增 check kind 已在 `jagent/evaluation.py` 实现，unit 测试见 `tests/v8_eval/test_live_api_checks.py`。

## 运行方式（runner 已实现，本地 gitignored）

本地 live runner（`scripts/` 下，gitignored，未进公开树）：

1. 检查 `order-service-api` healthy、`8100/healthz`、JAgent active env；
2. 每个 case 独立 session，发 `turns`；`waiting_human` 时代批（记录次数）；
3. 读 `/console` `/verify` `/export`，执行 checks；
4. 写运行时报告目录（gitignored）：`<timestamp>-<model>-<commit>/report.json/md`；
5. **不重置数据**；唯一邮箱/商品隔离。

## 与 v1 的关系

- v1（`jagent/config/eval/tasks.toml`）：确定性 stub，评 harness，进 CI，15/15 基线。
- v2（本目录）：真实模型 + Docker + 真实 HTTP，评能力，不进 CI，0/7 基线。
- 两者不互相对照；v2 按 `model × commit × case set` 对照。
- 先让当前 7 个 case 稳定通过（k=1），再上 `k=3` pass^3。

## 相关文档

- 失败台账：`tests/fixtures/live_api/LEDGER.md`
- 失败证据：`tests/fixtures/live_api/cases/*.json`
- 完整设计记录在本目录与本地设计记录（gitignored，不进入公开树）。
