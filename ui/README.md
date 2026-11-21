# JAgent 控制面板（v8）

一个对话式的任务控制面板：左边和 JAgent 说话，右边看任务状态、步骤和过程。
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
| 完整链路（左） | 任务按「受理 → 计划 → 执行 → 验收 → 交付」五段叙事：每段一句人话 + 一盏灯 + 事件数；失败行折叠时也亮红；点段头展开该段过程事件，再点事件行看原始 payload。交付段显示档位与退回原因（来自对话回复的 delivery；历史 run 拿不到 delivery，只显示终态事实，不猜） |
| 对话（中） | `message` 原样显示；`needs_input` 的 `choices` 是可点按钮，点击会带着上一句话和 `{slot: value}` 再发一轮 |
| 批准闸门 | 显示 `approval.what`（工具 + 参数，等宽原文），批准 / 拒绝都必须先看懂这一条 |
| 后端日志（右） | 进程日志 SSE 推流（D-039），是运维观测不是事件；与链路严格分离 |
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
| `listSessions()` / `createSession()` | `GET/POST /api/sessions` |
| `sessionMetrics(sessionId?)` | `GET /api/metrics/session` |
| `verifyRun(runId)` | `GET /api/runs/{id}/verify` |
| `pollLogs(after)` | `GET /api/logs?after=`（运维日志，与事件流严格分离） |

事件轮询按 `next_seq` 前进，1s 一次；终态之后只再读一次。
事件 payload 由后端原样返回，但审批 token 不会下发。

## 文件

- `src/App.tsx` — 三栏布局、会话/run 状态与轮询
- `src/components/ConversationPanel.tsx` — 对话与选项按钮
- `src/components/DataFlowPanel.tsx` — 任务过程（`run.steps` 状态流）
- `src/components/LogsPanel.tsx` — 右栏进程日志（`/api/logs`，运维视角）
- `src/components/VerifyDrawer.tsx` — 声称 vs 事件证据核对（D-032）
- `src/components/MetricStrip.tsx` — 会话级指标条（D-031 S2）
- `src/components/ApprovalGate.tsx` — `approval.what` + 批准/拒绝
- `src/components/Topology.tsx` — 步骤状态图
- `src/lib/api.ts` — v8 类型与唯一 HTTP 出口
- `src/lib/kernel.ts` — 状态/事件到人话和灯色的翻译
- `src/lib/chat.ts` / `src/lib/cx.ts` — chat 轮次状态与类名工具

## 视觉

保留原来的终端语言：Geist / Geist Mono、方角、发丝线、扫描线、状态灯和黑白两套
CSS 变量配色。颜色只给状态：绿=通过/完成，黄=进行中/待确认，红=失败，灰=未开始。
