# JAgent 控制面板（v8）

一个对话式的任务控制面板：中栏和 JAgent 说话，左栏看任务星图，右栏看业务日志与指标。
界面只投影运行时给出的事实，不自己发明运行、步骤或结论。

## 跑起来

后端一个进程同时提供 API 和构建好的面板（在仓库根目录）：

```bash
uv run python -m jagent.api   # 打开 http://127.0.0.1:8021
```

前端开发（Vite 把 `/chat`、`/runs`、`/healthz`、`/api` 代理到 8021）：

```bash
cd ui
npm install
npm run dev      # http://localhost:5273
npm run build    # tsc --noEmit + vite build，产物在 ui/dist
```

`jagent/api/app.py` 在所有 API 路由之后挂载 `ui/dist`；没有构建产物时回退到
`jagent/api/static/index.html`。所以先 build 再起服务，才能看到新的面板。

## 面板上有什么

| 区域 | 看什么 |
|---|---|
| 任务星图（左） | `/api/runs/{id}/timeline` 的节点画成上下排布的三维星座：一个节点一颗星，颜色取该步最终状态；点星读阶段、标题、详情与 seq。历史 run 只显示终态事实，不编排故事 |
| 对话（中） | 一次回答 = **事实卡**（代码写，默认 6 行折叠）+ **解读气泡**（模型写）；`needs_input` 的 `choices` 是可点按钮，点击会带着上一句话和 `{slot: value}` 再发一轮 |
| 批准闸门 | 显示 `approval.what`（工具 + 参数，等宽原文），批准 / 拒绝都必须先看懂这一条 |
| 业务日志（右） | 进程日志 SSE 推流（D-039），按 `jagent` logger 过滤掉访问线；顶部是会话级大字指标（轮次/任务/完成率/模型/TOK）。日志是运维观测，不是事件 |
| 命令条 | 唯一输入框；回车发送，Shift+回车换行 |

默认视角不出现 `attempt_id`、`lease`、`event_id`、`plan_hash` 这类实现词。
需要精确核对的内容（命令、参数、步骤 id）只以等宽原文出现在确认区和详情里。

## 数据从哪来

全部出口集中在 `src/lib/api.ts`：

| 函数（节选） | 后端 |
|---|---|
| `chat(text, answers?, sessionId?)` | `POST /chat` |
| `decide(runId, decision, comment?)` | `POST /runs/{id}/decision` |
| `cancel(runId, reason?)` | `POST /runs/{id}/cancel` |
| `getRun(runId)` / `listRuns(limit)` | `GET /runs/{id}` / `GET /api/runs` |
| `pollEvents(runId, afterSeq)` | `GET /api/runs/{id}/events?after_seq=` |
| `timeline(runId)` | `GET /api/runs/{id}/timeline` |
| `listSessions()` / `createSession()` | `GET/POST /api/sessions` |
| `sessionMetrics(sessionId?)` | `GET /api/metrics/session` |
| `verifyRun(runId)` | `GET /api/runs/{id}/verify` |

右栏日志走 `EventSource('/api/logs/stream')`（回放 → 实时 → 心跳），不再轮询。
事件 payload 由后端原样返回，但审批 token 不会下发。

## 文件

- `src/App.tsx` — 三栏布局、会话/run 状态与轮询
- `src/components/DataFlowPanel.tsx` — 左栏容器（星图 + 选中节点详情）
- `src/components/StarMap.tsx` — three.js 星座（上下排布、明暗双主题、点击选中）
- `src/components/ConversationPanel.tsx` — 对话、事实卡与选项按钮
- `src/components/LogsPanel.tsx` — 右栏业务日志 + 会话指标（SSE）
- `src/components/VerifyDrawer.tsx` — 声称 vs 事件证据核对（D-032；当前未接线）
- `src/components/ApprovalGate.tsx` — `approval.what` + 批准/拒绝
- `src/lib/api.ts` — v8 类型与唯一 HTTP 出口
- `src/lib/kernel.ts` — run/step 状态与日志级别到人话和灯色的翻译
- `src/lib/chat.ts` / `src/lib/cx.ts` — chat 轮次状态与类名工具

## 视觉

保留原来的终端语言：Geist / Geist Mono、方角、发丝线、扫描线、状态灯和黑白两套
CSS 变量配色。颜色只给状态：绿=通过/完成，黄=进行中/待确认，红=失败，灰=未开始。
