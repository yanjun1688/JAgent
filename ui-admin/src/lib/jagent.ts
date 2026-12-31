/**
 * The v8 runtime HTTP contract.
 *
 * Production: the Python process serves `ui/dist` and these routes on one
 * origin. Development: Vite proxies the same paths to 127.0.0.1:8021, so the
 * browser never needs CORS.
 *
 * The panel only projects what the runtime returns. It does not invent a run,
 * a step, or a verdict. Logs (`/api/logs`) are operational telemetry — they
 * are NOT events; the event stream and the log stream never merge.
 */
import { parseWritebackBody } from './pes-format'

export type ChatStatus =
  | 'needs_input'
  | 'answered'
  | 'waiting_human'
  | 'failed'
  | 'cancelled'

export interface Choice {
  label: string
  value: string
}

/** A step as the API reports it. `status` is the runtime's own word. */
export interface StepView {
  id: string
  status: string
  /** D-062: contract / execution_only / not_applicable. */
  verification?: string
  postcondition?: string
}

/** D-062 verification counts. They describe evidence, not semantic truth. */
export interface VerificationView {
  contract: number
  execution_only: number
  not_applicable: number
  verified_steps?: number
  execution_only_steps?: number
}

export interface ResultView {
  verdict: string
  summary: string
  steps: StepView[]
  verification?: VerificationView
}

/** What the human is about to approve. `what` must be shown verbatim. */
export interface ApprovalView {
  step_id: string
  what: string
  expires_at?: number
}

export interface PendingQuestion {
  text: string
  options: string[]
  slot: string
}

export interface ChatReply {
  status: ChatStatus
  message: string
  session_id?: string
  slot?: string
  choices?: Choice[]
  run_id?: string
  result?: ResultView
  /** 本次回答：事实块 + 解读 + 降级原因（D-060）。 */
  delivery?: DeliveryView
  approval?: ApprovalView
  mode?: 'single' | 'multi'
  job_id?: string
  job?: JobView
}

export interface DeliveryView {
  /** 代码写的事实块。 */
  facts?: string
  /** 模型写的解读；可为空。 */
  interpretation?: string
  /** 只表达"模型没给出话"这一类降级。 */
  fallback?: { bool?: boolean; reason?: string }
  /** 成功 fs.read 的完整正文；不依赖模型复述。 */
  documents?: DeliveryDocumentView[]
}

export interface DeliveryDocumentView {
  path: string
  content: string
  mime: string
  language: string
  bytes: number
  truncated?: boolean
}

export interface RunView {
  status: string
  summary: string
  steps: StepView[]
  verification?: VerificationView
  needs_human: boolean
  question: PendingQuestion | null
  approval: ApprovalView | null
}

export interface RunRow {
  run_id: string
  status: string
  summary: string
  updated_seq: number
  /** 最后一条事件时间（ISO）；统一执行记录用它排序。 */
  at?: string
}

/**
 * 一条原始事件：append-only 事件库的原样投影。
 *
 * 不折叠、不改写；`payload` 是落账时的原样字典。
 */
export interface RequestEvent {
  seq: number
  type: string
  /** 所属阶段（planning / executing / summarizing）；没有阶段的事件为空串。 */
  stage: string
  /** 落账时间（epoch 秒）。 */
  at: number
  step_id: string | null
  payload: Record<string, unknown>
}

export interface RequestEventsPage {
  request_id: string
  events: RequestEvent[]
}

export interface RunsPage {
  runs: RunRow[]
}

// --------------------------------------------------------------------------- //
// 运行台（U1 投影）：turn 的环 / 步骤 / 事件流 / 部件活跃度
// --------------------------------------------------------------------------- //

export interface ConsolePhase {
  id: string
  label: string
  count: number
  active: boolean
}

export interface ConsoleStep {
  id: string
  tool: string
  arg: string
  gated: boolean
  required: boolean
  status: string
  verification: string
  attempts: number
  dispatched: boolean
  finished: boolean
  verified: boolean
  approval: string
  error_code: string
  /** 单次执行耗时（毫秒）；PES 后端在 step.finished 里给。 */
  duration_ms?: number | null
}

export interface FlowRow {
  seq: number
  at: number
  type: string
  phase: string
  src: string
  dst: string
  verb: string
  tone: string
  brief: string
  bytes: number
  delta_ms: number | null
  key: boolean
}

export interface ConsoleActivity {
  seq: number
  at: number
  tone: string
  phase: string
}

export interface ConsoleLoop {
  phases: ConsolePhase[]
  events: number
  round: number
  settled: number
  total: number
  debt: number
  duration_s: number
  status: string
}

export interface ConsoleStage {
  duration_ms: number | null
  version: string | null
}

export interface ConsoleRevision {
  kind: string
  version: number
  invalidated: string[]
  damage: number | null
}

export interface ConsoleDecision {
  step_id: string
  decision: string
  damage: number
  threshold: number
  attempt?: number
  failure_class?: string
  /** 失败发生在第几版计划上（v1/v2…），避免两次失败看起来像重复。 */
  plan_version?: number
}

export interface ConsoleWriteback {
  target: string
  payload_digest: string
}

export interface ConsolePlanAttempt {
  attempt: number
  plan_hash: string
  tasks: number
}

export interface ConsolePlanRejection {
  attempt: number | null
  /** replan 被拒时的计划版本（与 attempt 互斥；首次规划的草案才有 attempt）。 */
  plan_version?: number | null
  plan_hash: string
  issues: unknown[]
}

/** 控制面：阶段耗时、模型分布、计划修订、承诺裁决、写回。 */
export interface ConsoleControl {
  stages: Record<string, ConsoleStage>
  models_by_stage: Record<string, number>
  revisions: ConsoleRevision[]
  decisions: ConsoleDecision[]
  writebacks: ConsoleWriteback[]
  plan_attempts: ConsolePlanAttempt[]
  plan_rejections: ConsolePlanRejection[]
  degraded: boolean
}

/** S5：预算消耗与真实 token 用量。 */
export interface ConsoleCost {
  budget: Record<string, number>
  tokens_in: number
  tokens_out: number
  calls: number
}

export interface ConsoleView {
  run_id: string
  /** 这次 run 所属会话；对话页用它把历史接回来。 */
  session_id: string | null
  goal: string
  started_at: number
  last_at: number
  approval_labels: Record<string, string>
  loop: ConsoleLoop
  steps: ConsoleStep[]
  flow: { rows: FlowRow[]; folded: number }
  activity: Record<string, ConsoleActivity>
  terminal: { status: string; summary: string; verdict: string }
  unmapped_components: string[]
  empty: boolean
  /** 控制面（PES 专有）；老响应没有这个字段时为 undefined。 */
  control?: ConsoleControl
  /** 成本（S5）；老响应没有这个字段时为 undefined。 */
  cost?: ConsoleCost
}

export type Decision = 'approve' | 'reject'

// --------------------------------------------------------------------------- //
// 多对话（D-034）
// --------------------------------------------------------------------------- //

export interface SessionSummary {
  session_id: string
  turns: number
  runs: number
  first_at: number
  last_at: number
  title: string
  /** 该任务最近一次 run（点任务时直接把这个 run 放上运行台）。 */
  last_run_id?: string
}

export interface SessionsPage {
  sessions: SessionSummary[]
}

/** 会话消息投影：用户原话 + 助手回复（只读，来自事件流）。 */
export interface ConversationMessage {
  role: 'user' | 'agent'
  text: string
  facts: string
  documents?: DeliveryDocumentView[]
  at: number
  seq: number
}

export interface SessionMessagesPage {
  messages: ConversationMessage[]
}

// --------------------------------------------------------------------------- //
// 能力矩阵对 Planning 的投影（模型视角）
// --------------------------------------------------------------------------- //

/** Planning 真正看到的四个字段；工具名、命令模板、鉴权一律不下发。 */
export interface PlannerCapability {
  name: string
  when_to_use: string
  input_schema: Record<string, unknown>
  output_schema: Record<string, unknown>
}

export interface PlannerCapabilitiesPage {
  count: number
  capabilities: PlannerCapability[]
}

/** 会话记忆：键值小表，来自收口阶段（`last_conclusion` 等）。 */
export interface SessionMemoryPage {
  session_id: string
  memory: Record<string, string>
}

// --------------------------------------------------------------------------- //
// 验证对账（D-032：声称 vs 证据）
// --------------------------------------------------------------------------- //

export interface VerifyCheck {
  [key: string]: unknown
}

export interface VerifyStep {
  step_id: string
  tool: string
  /** 当前投影不给参数（PES 计划里是绑定模板，不是最终值）。 */
  args: Record<string, unknown>
  status: string
  verification: string
  /** 断言检查项；PES 目前恒为空，证据看 observations。 */
  checks: VerifyCheck[]
  observations: Record<string, unknown>
}

export interface VerifyView {
  run_id: string
  claimed: { verdict: string; fail_reason: string }
  verification: VerificationView
  /** 仅执行、没有合同断言的步数（是计数，不是名单）。 */
  execution_only_steps: number
  steps: VerifyStep[]
  model_calls: Array<Record<string, unknown>>
  consistent: boolean
  problems: string[]
}

// --------------------------------------------------------------------------- //
// 测试报告（test.run 产物）：逐条断言为什么过/不过
// --------------------------------------------------------------------------- //

export interface LogEntry {
  id: number
  at: number
  level: string
  logger: string
  message: string
}

export interface LogsPage {
  logs: LogEntry[]
  next: number
}

/** A friendly API refusal. The runtime always sends `{status, message}`. */
export class ApiError extends Error {
  constructor(
    readonly detail: string,
    readonly status: number
  ) {
    super(detail)
    this.name = 'ApiError'
  }
}

const BASE = (import.meta.env.VITE_API_BASE as string | undefined) ?? ''

/** 非 2xx 一律转 `ApiError`：运行时通常给 `{status, message}`，纯文本也要能报错。 */
async function refuse(response: Response): Promise<never> {
  let detail = `${response.status} ${response.statusText}`
  try {
    const body = (await response.json()) as {
      message?: unknown
      detail?: unknown
    }
    const message = body.message ?? body.detail
    if (message) detail = String(message)
  } catch {
    // A non-JSON refusal is still a refusal; keep the status line.
  }
  throw new ApiError(detail, response.status)
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  let response: Response
  try {
    response = await fetch(`${BASE}${path}`, {
      ...init,
      headers: { 'Content-Type': 'application/json', ...(init?.headers ?? {}) },
    })
  } catch {
    throw new ApiError('连不上本地服务，请确认它还在运行。', 0)
  }
  if (!response.ok) await refuse(response)
  return (await response.json()) as T
}

/** `text/plain` 端点（写回正文、产物内容）：不假设 JSON。 */
async function requestText(path: string): Promise<string> {
  let response: Response
  try {
    response = await fetch(`${BASE}${path}`)
  } catch {
    throw new ApiError('连不上本地服务，请确认它还在运行。', 0)
  }
  if (!response.ok) await refuse(response)
  return await response.text()
}

const post = <T>(path: string, body: unknown): Promise<T> =>
  request<T>(path, { method: 'POST', body: JSON.stringify(body) })

const put = <T>(path: string, body: unknown): Promise<T> =>
  request<T>(path, { method: 'PUT', body: JSON.stringify(body) })

const del = <T>(path: string): Promise<T> =>
  request<T>(path, { method: 'DELETE' })

/** 被测环境（D-086 W1）：API 恒脱敏视图——auth.value 永远是 `***`。 */
export interface EnvironmentAuth {
  type: string
  value: string
}

export interface EnvironmentRow {
  env_id: string
  name: string
  base_url: string
  auth: EnvironmentAuth
  headers?: Record<string, string>
  credential_id?: string
  note: string
  status: string
  start_command?: string
  bridge_status?: string
  tools_count?: number
  status_detail?: string
  /** 后端按 127.0.0.1 / localhost / ::1 判定；前端禁止再解析 base_url。 */
  is_local: boolean
  /** 仅 invalid 行携带原因。 */
  reason?: string
}

export interface EnvironmentsPage {
  environments: EnvironmentRow[]
  active: string | null
}

/** 新建/编辑只发 PES 真正会用的字段：端点 + 凭据。 */
export interface EnvironmentUpsert {
  env_id: string
  name: string
  base_url: string
  auth: EnvironmentAuth
  headers?: Record<string, string>
  credential_id?: string
  note: string
  start_command?: string
}

export interface CredentialRow {
  cred_id: string
  name: string
  scheme: string
  env_ref: string
  header_name: string
  param_name: string
  username: string
  note: string
  configured: boolean
  secret_mask: string
  used_by: string[]
}

export interface CredentialsPage {
  credentials: CredentialRow[]
}

export interface CredentialUpsert {
  cred_id: string
  name: string
  scheme: string
  secret?: string
  env_ref?: string
  header_name?: string
  param_name?: string
  username?: string
  note?: string
}

export interface RunExport {
  run_id: string
  one_pager: string
  evidence_package: string
}

/** 知识档案（M7/W5）：每环境一本书（索引 + 章节，数据根 markdown）。 */
export interface KnowledgePage {
  env_id: string
  index: string
  chapters: string[]
}

export interface SkillRow {
  name: string
  description: string
  status: string
  reason?: string
}

export interface SkillsPage {
  skills: SkillRow[]
}

export interface KnowledgeCoverage {
  known: string[]
  touched: string[]
  unexplored: string[]
}

// ---------------------------------------------------------------------------
// 测试平台：Spec / TestPlan / TestRun（V8 产品层）
// ---------------------------------------------------------------------------

export const api = {
  health: () => request<{ ok: boolean }>('/healthz'),

  /** 测试平台：上传/解析 API 文档。 */
  chat: (text: string, answers?: Record<string, string>, sessionId?: string) =>
    post<ChatReply>('/chat', {
      text,
      answers: answers ?? null,
      session_id: sessionId ?? '',
    }),
  chatStream: async (
    text: string,
    answers: Record<string, string> | undefined,
    sessionId: string | undefined,
    handlers: {
      onJobStarted?: (ev: { job_id: string; max_epochs: number }) => void
      onEpoch?: (ev: { job_id: string; epoch: number; run_id: string }) => void
      onStage?: (ev: { stage: string; run_id: string }) => void
      onPlan?: (ev: {
        version: number
        steps: Array<{ id: string; tool: string }>
        run_id: string
      }) => void
      onStep?: (ev: {
        step_id: string
        tool: string
        status: string
        error_code?: string | null
        run_id: string
      }) => void
      onDelta?: (text: string) => void
      onReply?: (reply: ChatReply) => void
    },
    options?: {
      mode?: 'auto' | 'single' | 'multi'
      maxEpochs?: number
      signal?: AbortSignal
    }
  ): Promise<ChatReply | null> => {
    const res = await fetch(`${BASE}/chat/stream`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      signal: options?.signal,
      body: JSON.stringify({
        text,
        answers: answers ?? null,
        session_id: sessionId ?? '',
        mode: options?.mode ?? 'auto',
        max_epochs: options?.maxEpochs ?? null,
      }),
    })
    if (!res.ok || !res.body) {
      throw new Error(`${res.status}: ${await res.text()}`)
    }
    const reader = res.body.getReader()
    const decoder = new TextDecoder()
    let buffer = ''
    let finalReply: ChatReply | null = null

    const processFrame = (block: string) => {
      const trimmed = block.trim()
      if (!trimmed) return
      let eventName = 'message'
      const dataLines: string[] = []
      for (const line of trimmed.split('\n')) {
        if (line.startsWith('event:')) {
          eventName = line.slice(6).trim()
        } else if (line.startsWith('data:')) {
          dataLines.push(line.slice(5).trim())
        }
      }
      if (dataLines.length === 0) return
      const payload = JSON.parse(dataLines.join('\n')) as Record<
        string,
        unknown
      >
      if (eventName === 'job_started') {
        handlers.onJobStarted?.(payload as { job_id: string; max_epochs: number })
      } else if (eventName === 'epoch') {
        handlers.onEpoch?.(
          payload as { job_id: string; epoch: number; run_id: string }
        )
      } else if (eventName === 'stage') {
        handlers.onStage?.(payload as { stage: string; run_id: string })
      } else if (eventName === 'plan') {
        handlers.onPlan?.(
          payload as {
            version: number
            steps: Array<{ id: string; tool: string }>
            run_id: string
          }
        )
      } else if (eventName === 'step') {
        handlers.onStep?.(
          payload as {
            step_id: string
            tool: string
            status: string
            error_code?: string | null
            run_id: string
          }
        )
      } else if (eventName === 'delta') {
        const chunk = typeof payload.text === 'string' ? payload.text : ''
        if (chunk) handlers.onDelta?.(chunk)
      } else if (eventName === 'reply') {
        finalReply = payload as unknown as ChatReply
        handlers.onReply?.(finalReply)
      } else if (eventName === 'error') {
        throw new Error(String(payload.detail ?? '流式执行失败'))
      }
    }

    while (true) {
      const { value, done } = await reader.read()
      if (done) {
        buffer = (buffer + decoder.decode()).replace(/\r\n/g, '\n')
        break
      }
      buffer = (buffer + decoder.decode(value, { stream: true })).replace(
        /\r\n/g,
        '\n'
      )
      let sep = buffer.indexOf('\n\n')
      while (sep !== -1) {
        processFrame(buffer.slice(0, sep))
        buffer = buffer.slice(sep + 2)
        sep = buffer.indexOf('\n\n')
      }
    }
    let sep = buffer.indexOf('\n\n')
    while (sep !== -1) {
      processFrame(buffer.slice(0, sep))
      buffer = buffer.slice(sep + 2)
      sep = buffer.indexOf('\n\n')
    }
    if (buffer.trim()) {
      processFrame(buffer)
    }
    return finalReply
  },

  /** Approve or reject the command the runtime is parked on. */
  decide: (runId: string, decision: Decision, comment = '') =>
    post<ChatReply>(`/runs/${encodeURIComponent(runId)}/decision`, {
      decision,
      comment,
    }),

  /** Cancel a live run (D-028). Terminal runs answer 409. */
  cancel: (runId: string, reason = '') =>
    post<ChatReply>(`/runs/${encodeURIComponent(runId)}/cancel`, { reason }),

  getRun: (runId: string) =>
    request<RunView>(`/runs/${encodeURIComponent(runId)}`),

  /** Newest first, already sorted by the runtime. */
  listRuns: (limit = 50) => request<RunsPage>(`/api/runs?limit=${limit}`),

  /** 运行台单快照（环/步骤/事件流/部件活跃度）；一次轮询只读一个端点。 */
  consoleView: (runId: string) =>
    request<ConsoleView>(`/api/runs/${encodeURIComponent(runId)}/console`),

  /** Sessions (D-034). New conversations register their stack on creation. */
  listSessions: () => request<SessionsPage>('/api/sessions'),
  createSession: () => post<{ session_id: string }>('/api/sessions', {}),
  /** 会话历史消息（只读投影）：刷新/切任务时把对话接回来。 */
  sessionMessages: (sessionId: string, limit = 200) =>
    request<SessionMessagesPage>(
      `/api/sessions/${encodeURIComponent(sessionId)}/messages?limit=${limit}`
    ),

  /** 被测环境管理（M1/W1）：CRUD + 激活绑定。激活触发后端重建工具表。 */
  listEnvironments: () => request<EnvironmentsPage>('/api/environments'),
  addEnvironment: (payload: EnvironmentUpsert) =>
    post<{ status: string }>('/api/environments', payload),
  updateEnvironment: (envId: string, payload: EnvironmentUpsert) =>
    put<{ status: string }>(
      `/api/environments/${encodeURIComponent(envId)}`,
      payload
    ),
  deleteEnvironment: (envId: string) =>
    del<{ status: string }>(`/api/environments/${encodeURIComponent(envId)}`),
  activateEnvironment: (envId: string) =>
    post<{ status: string }>(
      `/api/environments/${encodeURIComponent(envId)}/activate`,
      {}
    ),
  deactivateOneEnvironment: (envId: string) =>
    post<{ status: string; env_id: string; enabled: boolean }>(
      `/api/environments/${encodeURIComponent(envId)}/deactivate`,
      {}
    ),
  pingEnvironment: (envId: string) =>
    post<{
      ok: boolean
      env_id: string
      tools_count: number
      latency_ms: number
      error: string
    }>(`/api/environments/${encodeURIComponent(envId)}/ping`, {}),
  startEnvironment: (envId: string) =>
    post<{
      ok: boolean
      env_id: string
      tools_count: number
      detail: string
    }>(`/api/environments/${encodeURIComponent(envId)}/start`, {}),
  probeAllEnvironments: () =>
    post<{
      ok: boolean
      online: number
      offline: number
      total: number
      started: string[]
      skipped: { env_id: string; reason: string }[]
      health: Record<
        string,
        {
          status: string
          tools_count: number
          detail: string
          checked_at: number
        }
      >
    }>('/api/environments/probe-all', {}),
  deactivateEnvironment: () =>
    post<{ status: string }>('/api/environments/deactivate', {}),

  /** 共享 MCP 凭据库。 */
  listCredentials: () => request<CredentialsPage>('/api/credentials'),
  addCredential: (payload: CredentialUpsert) =>
    post<{ status: string; credential: CredentialRow }>(
      '/api/credentials',
      payload
    ),
  updateCredential: (credId: string, payload: CredentialUpsert) =>
    put<{ status: string; credential: CredentialRow }>(
      `/api/credentials/${encodeURIComponent(credId)}`,
      payload
    ),
  deleteCredential: (credId: string) =>
    del<{ status: string }>(`/api/credentials/${encodeURIComponent(credId)}`),

  /** 导出（M6/W4）：终态 run 的一页结论与证据包。 */
  runExport: (runId: string) =>
    request<RunExport>(`/api/runs/${encodeURIComponent(runId)}/export`),

  /** 知识档案（M7/W5）：读端点即投影再物化——资产地图 = 索引页 + 章节。 */
  knowledgePage: (envId?: string) =>
    request<KnowledgePage>(
      `/api/knowledge${envId ? `?env_id=${encodeURIComponent(envId)}` : ''}`
    ),
  knowledgeChapter: (envId: string, name: string) =>
    request<{ env_id: string; file: string; content: string }>(
      `/api/knowledge/${encodeURIComponent(envId)}/${encodeURIComponent(name)}`
    ),

  /** Claimed vs evidence, side by side (D-032). */
  verifyRun: (runId: string) =>
    request<VerifyView>(`/api/runs/${encodeURIComponent(runId)}/verify`),

  // ---- PES 原生端点（非 v8 兼容层）-------------------------------------- //

  /** 原始事件流：append-only 的唯一真相，只读、不折叠。 */
  requestEvents: (requestId: string) =>
    request<RequestEventsPage>(
      `/requests/${encodeURIComponent(requestId)}/events`
    ),

  /** 读取单条执行产物正文（例如子代理 journal.ndjson 或输出文件）。 */
  requestArtifactText: (requestId: string, artifactId: string) =>
    requestText(
      `/requests/${encodeURIComponent(requestId)}/artifacts/${encodeURIComponent(artifactId)}`
    ),

  /** 写回正文：target → 落账时的 JSON 字符串（后端 `read_back` 原样给）。 */
  requestWriteback: async (requestId: string) => {
    const text = await requestText(
      `/requests/${encodeURIComponent(requestId)}/writeback`
    )
    try {
      return parseWritebackBody(text)
    } catch {
      // 200 但 body 被网关/代理改写：报可读错误，不要静默当"没有写回"。
      throw new ApiError('写回正文不是 JSON（可能被网关或代理改写）', 200)
    }
  },

  /** 会话记忆：收口阶段写入的键值缓存，Planning 的提示。 */
  sessionMemory: (sessionId: string) =>
    request<SessionMemoryPage>(
      `/sessions/${encodeURIComponent(sessionId)}/memory`
    ),

  /** 模型视角：Planning 唯一可见的四个字段（其余一律不下发）。 */
  plannerCapabilities: () =>
    request<PlannerCapabilitiesPage>('/capabilities?view=planner'),

  /** Process log tail (D-036). `after=-1` returns the whole ring window. */
  pollLogs: (after: number) => request<LogsPage>(`/api/logs?after=${after}`),

  /** 日志流地址：`EventSource` 不走 fetch 封装，单独给 URL（含 VITE_API_BASE）。 */
  logStreamUrl: () => `${BASE}/api/logs/stream`,

  /** Skills (D-084): install/remove takes effect next turn; no restart. */
  addSkill: (repo: string, skill: string) =>
    post<{
      status: string
      skill: { name: string; description: string }
      effect: string
    }>('/api/skills', { repo, skill }),
  removeSkill: (name: string) =>
    del<{ status: string; effect: string }>(
      `/api/skills/${encodeURIComponent(name)}`
    ),

  /** Knowledge coverage: known chapters touched by this run. */
  knowledgeCoverage: (runId: string, envId?: string) =>
    request<KnowledgeCoverage>(
      `/api/knowledge/coverage?run_id=${encodeURIComponent(runId)}${envId ? `&env_id=${encodeURIComponent(envId)}` : ''}`
    ),

  /** E5 宏观多轮 Job 异步调度与 SSE 事件流。 */
  listJobs: (limit = 50) => request<JobsPage>(`/jobs?limit=${limit}`),
  createJob: (goal: string, maxEpochs?: number, background = true) =>
    post<JobView>('/jobs', {
      goal,
      max_epochs: maxEpochs ?? null,
      background,
    }),
  getJob: (jobId: string) =>
    request<JobView>(`/jobs/${encodeURIComponent(jobId)}`),
  decideJob: (jobId: string, decision: string, background = true) =>
    post<JobView>(`/jobs/${encodeURIComponent(jobId)}/decision`, {
      decision,
      background,
    }),
  answerJob: (jobId: string, text: string, background = true) =>
    post<JobView>(`/jobs/${encodeURIComponent(jobId)}/answer`, {
      text,
      background,
    }),
  cancelJob: (jobId: string, reason = 'user cancelled') =>
    post<JobView>(`/jobs/${encodeURIComponent(jobId)}/cancel`, { reason }),
  jobStreamUrl: (jobId: string, afterSeq = 0) =>
    `${BASE}/jobs/${encodeURIComponent(jobId)}/stream?after_seq=${afterSeq}`,

  /** 观测与评测聚合分页查询。 */
  analyticsActivity: (params: {
    q?: string
    kind?: string
    status?: string
    page?: number
    page_size?: number
  }) => {
    const qs = new URLSearchParams()
    if (params.q) qs.set('q', params.q)
    if (params.kind) qs.set('kind', params.kind)
    if (params.status) qs.set('status', params.status)
    if (params.page) qs.set('page', String(params.page))
    if (params.page_size) qs.set('page_size', String(params.page_size))
    return request<AnalyticsActivityResponse>(
      `/api/analytics/activity?${qs.toString()}`
    )
  },
  analyticsEvals: (params: {
    q?: string
    category?: string
    mode?: string
    status?: string
    run_id?: string
    hide_unrun?: boolean
    page?: number
    page_size?: number
  }) => {
    const qs = new URLSearchParams()
    if (params.q) qs.set('q', params.q)
    if (params.category) qs.set('category', params.category)
    if (params.mode) qs.set('mode', params.mode)
    if (params.status) qs.set('status', params.status)
    if (params.run_id) qs.set('run_id', params.run_id)
    if (params.hide_unrun) qs.set('hide_unrun', 'true')
    if (params.page) qs.set('page', String(params.page))
    if (params.page_size) qs.set('page_size', String(params.page_size))
    return request<AnalyticsEvalsResponse>(
      `/api/analytics/evals?${qs.toString()}`
    )
  },
  analyticsEvalsDiff: (base: string, target: string) => {
    const qs = new URLSearchParams({ base, target })
    return request<EvalDiffResponse>(`/api/analytics/evals/diff?${qs.toString()}`)
  },
  runEval: (mode: 'offline' | 'online', updateBaseline = true) =>
    post<{ run_id: string; mode: string; status: string; started_at: string }>(
      '/api/analytics/evals/run',
      { mode, update_baseline: updateBaseline }
    ),
  promoteEvalCase: (payload: {
    source_kind: 'run' | 'job'
    source_id: string
    prompt: string
    category?: string
    expected_status?: string
    must_use_tools?: string[]
  }) => post<Record<string, unknown>>('/api/analytics/evals/promote', payload),
  listMemory: (userId = 'default', status = 'all') => {
    const qs = new URLSearchParams({ user_id: userId, status })
    return request<MemoryListResponse>(`/api/memory?${qs.toString()}`)
  },
  createMemory: (payload: {
    content: string
    user_id?: string
    kind?: 'semantic' | 'episodic'
    tags?: string[]
    status?: 'active' | 'pending'
  }) => post<UserMemoryItem>('/api/memory', payload),
  updateMemory: (
    memId: string,
    payload: {
      content?: string
      kind?: 'semantic' | 'episodic'
      tags?: string[]
      status?: 'active' | 'pending' | 'dismissed'
    }
  ) => put<UserMemoryItem>(`/api/memory/${encodeURIComponent(memId)}`, payload),
  approveMemory: (memId: string) =>
    post<UserMemoryItem>(`/api/memory/${encodeURIComponent(memId)}/approve`, {}),
  dismissMemory: (memId: string) =>
    post<UserMemoryItem>(`/api/memory/${encodeURIComponent(memId)}/dismiss`, {}),
  deleteMemory: (memId: string) =>
    del<{ deleted: boolean; id: string }>(`/api/memory/${encodeURIComponent(memId)}`),
  updateMemorySettings: (payload: {
    user_id?: string
    auto_extract?: boolean
    auto_approve?: boolean
  }) => put<MemorySettings>('/api/memory/settings', payload),
  listSkills: (userId = 'default') => {
    const qs = new URLSearchParams({ user_id: userId })
    return request<SkillListResponse>(`/api/skills?${qs.toString()}`)
  },
  createSkill: (payload: {
    name: string
    description: string
    triggers: string[]
    instructions: string
    recommended_capabilities?: string[]
    prompt_template?: string
    user_id?: string
  }) => post<SkillItem>('/api/skills', payload),
  updateSkill: (
    skillId: string,
    payload: {
      user_id?: string
      enabled?: boolean
      name?: string
      description?: string
      triggers?: string[]
      instructions?: string
      recommended_capabilities?: string[]
      prompt_template?: string
    }
  ) => put<SkillItem>(`/api/skills/${encodeURIComponent(skillId)}`, payload),
  deleteSkill: (skillId: string, userId = 'default') => {
    const qs = new URLSearchParams({ user_id: userId })
    return del<{ deleted: boolean; id: string }>(
      `/api/skills/${encodeURIComponent(skillId)}?${qs.toString()}`
    )
  },
  importSkill: (body: SkillImportBody) =>
    post<SkillItem>('/api/skills/import', body),
  getSkillFiles: (skillId: string, userId = 'default') => {
    const qs = new URLSearchParams({ user_id: userId })
    return request<SkillFilesResponse>(
      `/api/skills/${encodeURIComponent(skillId)}/files?${qs.toString()}`
    )
  },
  listLlmProviders: () =>
    request<{ providers: LlmProviderItem[]; active_model: string }>(
      '/api/llm-providers'
    ),
  createLlmProvider: (payload: LlmProviderPayload) =>
    post<LlmProviderItem>('/api/llm-providers', payload),
  updateLlmProvider: (id: string, payload: LlmProviderPayload) =>
    put<LlmProviderItem>(
      `/api/llm-providers/${encodeURIComponent(id)}`,
      payload
    ),
  setDefaultLlmProvider: (id: string) =>
    post<LlmProviderItem>(
      `/api/llm-providers/${encodeURIComponent(id)}/default`,
      {}
    ),
  testLlmProvider: (id: string) =>
    post<LlmProviderTestResult>(
      `/api/llm-providers/${encodeURIComponent(id)}/test`,
      {}
    ),
  deleteLlmProvider: (id: string) =>
    del<{ ok: boolean }>(`/api/llm-providers/${encodeURIComponent(id)}`),
  listStudioProjects: () =>
    request<{ projects: StudioProject[] }>('/api/studio/projects'),
  createStudioProject: (payload: {
    name: string
    base_url?: string
    credential_id?: string
    service_id?: string
  }) => post<StudioProject>('/api/studio/projects', payload),
  deleteStudioProject: (projectId: string) =>
    del<{ ok: boolean }>(
      `/api/studio/projects/${encodeURIComponent(projectId)}`
    ),
  importStudioSpec: (
    projectId: string,
    payload: {
      mode: 'paste' | 'url' | 'local_path'
      content?: string
      url?: string
      path?: string
    }
  ) =>
    post<StudioProject>(
      `/api/studio/projects/${encodeURIComponent(projectId)}/import-spec`,
      payload
    ),
  runStudioCompliance: (projectId: string) =>
    post<StudioComplianceReport>(
      `/api/studio/projects/${encodeURIComponent(projectId)}/compliance`,
      {}
    ),
  getStudioCases: (projectId: string) =>
    request<{ cases: StudioTestCase[] }>(
      `/api/studio/projects/${encodeURIComponent(projectId)}/cases`
    ),
  saveStudioCases: (projectId: string, cases: StudioTestCase[]) =>
    put<{ cases: StudioTestCase[] }>(
      `/api/studio/projects/${encodeURIComponent(projectId)}/cases`,
      { cases }
    ),
  generateStudioCases: (
    projectId: string,
    payload: {
      operation_ids?: string[]
      categories?: string[]
      custom_instructions?: string
    }
  ) =>
    post<{ cases: StudioTestCase[] }>(
      `/api/studio/projects/${encodeURIComponent(projectId)}/generate-cases`,
      payload
    ),
  planStudioRun: (
    projectId: string,
    payload: {
      base_url?: string
      credential_id?: string
      require_write_approval?: boolean
      cases?: StudioTestCase[]
    }
  ) =>
    post<{ steps: StudioRunStep[] }>(
      `/api/studio/projects/${encodeURIComponent(projectId)}/plan-run`,
      payload
    ),
  listStudioRuns: (projectId: string) =>
    request<{ runs: StudioRunDoc[] }>(
      `/api/studio/projects/${encodeURIComponent(projectId)}/runs`
    ),
  startStudioRun: (
    projectId: string,
    payload: {
      base_url?: string
      credential_id?: string
      require_write_approval?: boolean
      cases?: StudioTestCase[]
    }
  ) =>
    post<StudioRunDoc>(
      `/api/studio/projects/${encodeURIComponent(projectId)}/runs`,
      payload
    ),
  decideStudioRun: (runId: string, decision: 'approve' | 'reject') =>
    post<StudioRunDoc>(
      `/api/studio/runs/${encodeURIComponent(runId)}/decision`,
      { decision }
    ),
  forkStudioRun: (
    runId: string,
    fromStepIndex: number,
    overrides: Record<string, unknown> = {}
  ) =>
    post<StudioRunDoc>(`/api/studio/runs/${encodeURIComponent(runId)}/fork`, {
      from_step_index: fromStepIndex,
      overrides,
    }),
  diagnoseStudioRun: (runId: string) =>
    post<{ run_id: string; diagnosis: string }>(
      `/api/studio/runs/${encodeURIComponent(runId)}/diagnose`,
      {}
    ),
  getStudioRunReport: (runId: string) =>
    fetch(`${BASE}/api/studio/runs/${encodeURIComponent(runId)}/report`).then(
      async (r) => {
        if (!r.ok) throw new ApiError(await r.text(), r.status)
        return r.text()
      }
    ),
  generateStudioFlow: (projectId: string, payload: { goal?: string }) =>
    post<{ cases: StudioTestCase[] }>(
      `/api/studio/projects/${encodeURIComponent(projectId)}/generate-flow`,
      payload
    ),
  getOpsOverview: () => request<OpsOverview>('/api/ops/overview'),
  listOpsServices: () =>
    request<{ services: OpsService[] }>('/api/ops/services'),
  createOpsService: (payload: {
    name: string
    workspace_path: string
    compose_file?: string
    base_url?: string
    health_url?: string
    openapi_url?: string
    api_project_id?: string
    sla_latency_ms?: number
    runtime_mode?: 'docker' | 'local_process'
    port?: number
  }) => post<OpsService>('/api/ops/services', payload),
  updateOpsService: (
    serviceId: string,
    payload: {
      name: string
      workspace_path: string
      compose_file?: string
      base_url?: string
      health_url?: string
      openapi_url?: string
      api_project_id?: string
      sla_latency_ms?: number
      runtime_mode?: 'docker' | 'local_process'
      port?: number
    }
  ) =>
    put<OpsService>(
      `/api/ops/services/${encodeURIComponent(serviceId)}`,
      payload
    ),
  deleteOpsService: (serviceId: string) =>
    del<{ ok: boolean }>(`/api/ops/services/${encodeURIComponent(serviceId)}`),
  inspectOpsService: (serviceId: string) =>
    post<OpsInspectResult>(
      `/api/ops/services/${encodeURIComponent(serviceId)}/inspect`,
      {}
    ),
  checkOpsDrift: (serviceId: string) =>
    post<OpsDriftResult>(
      `/api/ops/services/${encodeURIComponent(serviceId)}/drift`,
      {}
    ),
  listOpsSignals: (serviceId: string, limit = 50) =>
    request<{ signals: OpsSignal[] }>(
      `/api/ops/services/${encodeURIComponent(serviceId)}/signals?limit=${limit}`
    ),
  listOpsRunbooks: () =>
    request<{ runbooks: OpsRunbookSpec[] }>('/api/ops/runbooks'),
  listOpsExecutions: (serviceId = '') =>
    request<{ executions: OpsExecution[] }>(
      serviceId
        ? `/api/ops/executions?service_id=${encodeURIComponent(serviceId)}`
        : '/api/ops/executions'
    ),
  triggerOpsExecution: (payload: {
    service_id: string
    runbook_id: string
    params?: Record<string, unknown>
  }) => post<OpsExecution>('/api/ops/executions', payload),
  decideOpsExecution: (
    execId: string,
    decision: 'approve' | 'reject',
    comment = ''
  ) =>
    post<OpsExecution>(
      `/api/ops/executions/${encodeURIComponent(execId)}/decision`,
      { decision, comment }
    ),
  listOpsIncidents: (serviceId = '') =>
    request<{ incidents: OpsIncident[] }>(
      serviceId
        ? `/api/ops/incidents?service_id=${encodeURIComponent(serviceId)}`
        : '/api/ops/incidents'
    ),
  createOpsIncident: (payload: {
    service_id: string
    title: string
    severity?: string
  }) => post<OpsIncident>('/api/ops/incidents', payload),
  investigateOpsIncident: (incidentId: string) =>
    post<OpsIncident>(
      `/api/ops/incidents/${encodeURIComponent(incidentId)}/investigate`,
      {}
    ),
  remediateOpsIncident: (incidentId: string) =>
    post<OpsIncident>(
      `/api/ops/incidents/${encodeURIComponent(incidentId)}/remediate`,
      {}
    ),
  resolveOpsIncident: (incidentId: string) =>
    post<OpsIncident>(
      `/api/ops/incidents/${encodeURIComponent(incidentId)}/resolve`,
      {}
    ),
  deleteOpsIncident: (incidentId: string) =>
    del<{ ok: boolean }>(
      `/api/ops/incidents/${encodeURIComponent(incidentId)}`
    ),
  contextSessions: () =>
    request<{ sessions: ContextSessionInspect[] }>('/api/context/sessions'),
  inspectContextSession: (sessionId: string) =>
    request<ContextSessionInspect>(
      `/api/context/sessions/${encodeURIComponent(sessionId)}/inspect`
    ),
  compactContextSession: (sessionId: string) =>
    post<ContextCompactResponse>(
      `/api/context/sessions/${encodeURIComponent(sessionId)}/compact`,
      {}
    ),
  copilotTools: () =>
    request<{ tools: CopilotToolSpec[] }>('/api/copilot/tools'),
  listCopilotSessions: () =>
    request<{ sessions: CopilotSessionSummary[] }>('/api/copilot/sessions'),
  createCopilotSession: (title = '') =>
    post<CopilotSessionSummary>('/api/copilot/sessions', { title }),
  getCopilotSession: (sessionId: string) =>
    request<CopilotSessionDetail>(
      `/api/copilot/sessions/${encodeURIComponent(sessionId)}`
    ),
  deleteCopilotSession: (sessionId: string) =>
    del<{ ok: boolean }>(
      `/api/copilot/sessions/${encodeURIComponent(sessionId)}`
    ),
  sendCopilotMessage: (sessionId: string, content: string) =>
    post<CopilotTurnResponse>(
      `/api/copilot/sessions/${encodeURIComponent(sessionId)}/messages`,
      { content }
    ),
  streamCopilotMessage: async (
    sessionId: string,
    content: string,
    onEvent: (ev: { event: string; data: Record<string, unknown> }) => void
  ): Promise<CopilotTurnResponse> => {
    const res = await fetch(
      `/api/copilot/sessions/${encodeURIComponent(sessionId)}/messages/stream`,
      {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ content }),
      }
    )
    if (!res.ok || !res.body) {
      throw new ApiError(await res.text(), res.status)
    }
    const reader = res.body.getReader()
    const decoder = new TextDecoder()
    let buffer = ''
    let donePayload: CopilotTurnResponse | null = null
    while (true) {
      const { value, done } = await reader.read()
      if (done) break
      buffer += decoder.decode(value, { stream: true })
      const blocks = buffer.split('\n\n')
      buffer = blocks.pop() ?? ''
      for (const block of blocks) {
        const lines = block.split('\n')
        let event = 'message'
        let rawData = '{}'
        for (const line of lines) {
          if (line.startsWith('event:')) event = line.slice(6).trim()
          else if (line.startsWith('data:')) rawData = line.slice(5).trim()
        }
        try {
          const data = JSON.parse(rawData) as Record<string, unknown>
          onEvent({ event, data })
          if (event === 'done') {
            donePayload = data as unknown as CopilotTurnResponse
          }
        } catch {
          // ignore malformed keep-alive frames
        }
      }
    }
    if (!donePayload) {
      throw new Error('流式响应未正常结束')
    }
    return donePayload
  },
  workbenchSummary: () =>
    request<WorkbenchSummary>('/api/workbench/summary'),
}

export interface JobCheckpointStep {
  id: string
  capability?: string
  tool?: string
  status: string
  verification?: string
  args_excerpt?: string
  observations_excerpt?: string
}

export interface JobEpochView {
  epoch: number
  epoch_run_id: string
  checkpoint?: {
    digest?: string
    summary?: { conclusion?: string; scope?: string }
    steps?: JobCheckpointStep[]
    artifacts?: { artifact_id: string }[]
  } | null
  checkpoint_digest?: string
  decision?: string
  reason?: string
  evidence_refs?: string[]
  next_focus?: string
}

export interface JobView {
  job_id: string
  parent_session_id?: string
  goal: string
  max_epochs: number
  status: string
  waiting_kind: string
  outcome: string
  reason: string
  epochs_used: number
  terminal: boolean
  events: number
  workspace_rel?: string
  epochs: JobEpochView[]
  rollups: Record<string, unknown>[]
  decisions: Record<string, unknown>[]
}

export interface JobsPage {
  jobs: JobView[]
}

export interface ActivityRow {
  id: string
  kind: 'job' | 'run'
  title: string
  status: string
  created_at: string
  duration_ms: number
  tokens_in: number
  tokens_out: number
  tokens_cached?: number
  epochs_used: number
  max_epochs: number
  replans: number
  failure_reason: string
  summary_text?: string
  steps?: EvalTraceStep[]
  tools: string[]
  detail_path: string
}

export interface AnalyticsActivityResponse {
  summary: {
    total: number
    completed: number
    failed: number
    blocked: number
    waiting_human: number
    cancelled: number
    active: number
    pass_rate: number
    total_tokens_in: number
    total_tokens_out: number
    total_tokens_cached?: number
    cache_hit_rate?: number
    avg_duration_ms: number
    total_replans: number
  }
  status_distribution: Array<{ status: string; count: number }>
  trend: Array<{
    label: string
    id: string
    kind: string
    title?: string
    created_at?: string
    duration_ms: number
    tokens: number
    tokens_in: number
    tokens_out: number
    status: string
  }>
  failure_reasons: Array<{ reason: string; count: number }>
  failure_groups?: Array<{ key: string; label: string; count: number }>
  items: ActivityRow[]
  page: number
  page_size: number
  total: number
  total_pages: number
  history?: EvalRunHistoryItem[]
  active_run?: {
    run_id: string
    mode: string
    model?: string
    started_at: string
  } | null
}

export interface EvalCheckItem {
  name: string
  label: string
  passed: boolean
  expected: string
  actual: string
  reason: string
  grader_type?: 'code' | 'model' | 'human'
  score?: number
}

export interface EvalTraceStep {
  step_id: string
  tool: string
  status: string
  duration_ms: number
  error_code?: string
}

export interface EvalCaseRow {
  id: string
  suite: string
  category: string
  mode: 'offline' | 'online'
  prompt: string
  tags: string[]
  expected_status: string
  actual_status?: string
  baseline_status: 'passed' | 'failed' | 'unrun'
  duration_ms: number
  tokens_in: number
  tokens_out: number
  tokens_cached?: number
  revisions: number
  first_try_plan_ok: boolean | null
  tools_used?: string[]
  reasons: string[]
  checks?: EvalCheckItem[]
  actual_output?: string
  trace_steps?: EvalTraceStep[]
  trials?: number
  passed_trials?: number
}

export interface EvalRunHistoryItem {
  run_id: string
  mode: string
  model: string
  timestamp: string
  total: number
  passed: number
  pass_rate: number
  p50_ms: number
  p95_ms: number
  total_tokens_in: number
  total_tokens_out: number
  total_tokens_cached?: number
  cache_hit_rate?: number
}

export interface UserMemoryItem {
  id: string
  user_id: string
  kind: 'semantic' | 'episodic'
  content: string
  tags: string[]
  source: 'manual' | 'explicit_chat' | 'auto_extracted'
  status: 'active' | 'pending' | 'dismissed'
  created_at: string
  updated_at: string
}

export interface MemorySettings {
  auto_extract: boolean
  auto_approve: boolean
}

export interface MemoryListResponse {
  items: UserMemoryItem[]
  pending_count: number
  settings: MemorySettings
}

export interface SkillImportBody {
  mode: 'paste' | 'url' | 'local_path'
  user_id?: string
  content?: string
  url?: string
  path?: string
  scripts?: Record<string, string>
}

export interface SkillFileEntry {
  path: string
  content: string
}

export interface SkillFilesResponse {
  id: string
  name: string
  version: string
  source_type: string
  source_ref: string
  risk_warnings: string[]
  files: SkillFileEntry[]
}

export interface SkillItem {
  id: string
  owner_user_id: string
  name: string
  description: string
  triggers: string[]
  instructions: string
  recommended_capabilities: string[]
  prompt_template: string
  enabled: boolean
  builtin: boolean
  updated_at: string
  version?: string
  source_type?: string
  source_ref?: string
  scripts?: string[]
  risk_warnings?: string[]
}

export interface SkillListResponse {
  items: SkillItem[]
}

export interface EvalDiffResponse {
  base_id: string
  target_id: string
  base_meta: Record<string, unknown>
  target_meta: Record<string, unknown>
  diff: {
    pass_rate_delta: number
    first_try_plan_rate_delta: number
    tokens_delta: number
    p50_ms_delta: number
    cache_hit_rate_delta: number
    regressions: string[]
    improvements: string[]
    added_cases: string[]
    removed_cases: string[]
  }
  changed_cases: Array<{
    case_id: string
    category: string
    change_type: 'regression' | 'improvement' | 'added' | 'removed'
    base_status: string
    target_status: string
    base_passed: boolean | null
    target_passed: boolean | null
    target_reasons: string[]
  }>
}

export interface AnalyticsEvalsResponse {
  baseline_meta: {
    run_id?: string
    model: string
    mode: string
    timestamp: string
    task_pass_rate: number
    first_try_plan_rate: number
    p50_ms: number
    p95_ms: number
    total_tokens_in: number
    total_tokens_out: number
    total_tokens_cached?: number
    cache_hit_rate?: number
  } | null
  categories: string[]
  summary: {
    total_cases: number
    offline_cases: number
    online_cases: number
    baseline_passed: number
    baseline_failed: number
    baseline_unrun: number
    baseline_pass_rate: number
  }
  by_category: Array<{
    category: string
    total: number
    passed: number
    failed: number
    unrun: number
    pass_rate: number
  }>
  failure_groups?: Array<{
    key: string
    label: string
    count: number
  }>
  status_distribution: Array<{ status: string; count: number }>
  items: EvalCaseRow[]
  page: number
  page_size: number
  total: number
  total_pages: number
  history?: EvalRunHistoryItem[]
  active_run?: {
    run_id: string
    mode: string
    model?: string
    started_at: string
  } | null
}


export interface LlmProviderItem {
  id: string
  name: string
  provider_type: 'openai' | 'anthropic' | 'gemini' | 'deepseek' | 'ollama' | 'custom'
  base_url: string
  model: string
  max_tokens: number
  timeout_s: number
  tiered_thinking: boolean
  is_default: boolean
  has_key: boolean
  key_hint: string
  updated_at: string
}

export interface LlmProviderPayload {
  name?: string
  provider_type: string
  base_url: string
  api_key?: string
  model: string
  max_tokens?: number
  timeout_s?: number
  tiered_thinking?: boolean
  is_default?: boolean
}

export interface LlmProviderTestResult {
  ok: boolean
  provider_id: string
  model: string
  latency_ms: number
  reply_excerpt: string
  error: string
}

export interface StudioOperation {
  operation_id: string
  method: string
  path: string
  summary: string
  description: string
  tags: string[]
  requires_auth: boolean
  is_write: boolean
}

export interface StudioComplianceReport {
  score: number
  total_operations: number
  passed_checks: number
  total_checks: number
  issues: Array<{
    severity: string
    operation_id: string
    target: string
    rule: string
    message: string
  }>
  llm_notes: string
  audited_at: string
}

export interface StudioProject {
  id: string
  name: string
  base_url: string
  credential_id: string
  title: string
  version: string
  servers: string[]
  operations: StudioOperation[]
  compliance: StudioComplianceReport | null
  updated_at: string
}

export interface StudioTestCase {
  id: string
  operation_id: string
  name: string
  category: 'positive' | 'negative' | 'boundary' | 'security'
  method: string
  path: string
  headers: Record<string, string>
  query_params: Record<string, unknown>
  body: unknown
  requires_auth: boolean
  is_write: boolean
  depends_on: string[]
  extract: Record<string, string>
  assertions: Array<{ type: string; expected?: unknown; path?: string }>
  enabled: boolean
}

export interface StudioRunStep {
  step_index: number
  step_id: string
  case_id: string
  name: string
  category: string
  method: string
  path: string
  base_url: string
  body: unknown
  is_write: boolean
  needs_approval: boolean
  approved: boolean
  status: string
  status_code: number | null
  latency_ms: number
  response_excerpt: string
  failures: string[]
  extracted: Record<string, unknown>
}

export interface StudioRunDoc {
  run_id: string
  project_id: string
  parent_run_id?: string
  forked_from_step?: number
  base_url: string
  status: string
  steps: StudioRunStep[]
  pending_approval: {
    token: string
    step_index: number
    step_id: string
    name: string
    method: string
    url: string
    body_preview: string
  } | null
  diagnosis: string
  started_at: string
  finished_at: string
  audit_digest: string
}

export function friendlyErrorMessage(error: unknown): string {
  const raw = error instanceof Error ? error.message : String(error ?? '')
  const trimmed = raw.trim()
  if (!trimmed) return '请求失败，请稍后重试'
  const lower = trimmed.toLowerCase()
  if (lower.includes('failed to fetch') || lower.includes('networkerror')) {
    return '网络连接失败，请确认本地 PES 后端（8021 端口）是否正常运行'
  }
  if (lower.includes('aborterror') || lower.includes('aborted')) {
    return '请求已取消或超时'
  }
  if (lower.includes('503') || lower.includes('service unavailable')) {
    return '后端服务暂不可用（503），请稍后再试'
  }
  if (lower.includes('500') || lower.includes('internal_error')) {
    return '服务内部异常（500），请查看运行日志定位原因'
  }
  return trimmed
}

export interface OpsService {
  service_id: string
  name: string
  workspace_path: string
  compose_file: string
  base_url: string
  health_url: string
  openapi_url: string
  api_project_id: string
  sla_latency_ms: number
  runtime_mode?: 'docker' | 'local_process'
  port?: number
  created_at: string
}

export interface OpsRunbookSpec {
  runbook_id: string
  version: string
  title: string
  description: string
  risk_level: 'low' | 'medium' | 'high'
  rollback_runbook_id: string
  impact_summary: string
}

export interface OpsExecution {
  exec_id: string
  service_id: string
  runbook_id: string
  version: string
  risk_level: string
  status: string
  params: Record<string, unknown>
  rollback_runbook_id: string
  impact_summary: string
  approval_comment: string
  output: Record<string, unknown>
  error: string
  created_at: string
  updated_at: string
}

export interface OpsSignal {
  signal_id: string
  service_id: string
  source: string
  severity: string
  summary: string
  metric_value: number | null
  details: Record<string, unknown>
  ts: string
}

export interface OpsIncident {
  incident_id: string
  service_id: string
  title: string
  severity: string
  status: string
  analysis_mode: string
  evidence_timeline: Array<{
    ts: string
    source: string
    severity: string
    summary: string
  }>
  root_causes: Array<{
    rank: number
    cause: string
    confidence: number
    evidence: string
  }>
  blast_radius: string
  plain_summary: string
  proposed_runbook: {
    runbook_id?: string
    params?: Record<string, unknown>
    reason?: string
  }
  remediation_exec_id: string
  created_at: string
  updated_at: string
}

export interface OpsInspectResult {
  service_id: string
  healthy: boolean
  containers_ok: boolean
  probe: Record<string, unknown>
  forecast: {
    at_risk: boolean
    reason: string
    recent_latencies_ms: number[]
    sla_latency_ms: number
  }
}

export interface OpsDriftResult {
  service_id: string
  has_drift: boolean
  baseline_count: number
  live_count: number
  added: string[]
  removed: string[]
}

export interface OpsOverview {
  services_total: number
  pending_approvals_count: number
  active_incidents_count: number
  services: OpsService[]
  pending_approvals: OpsExecution[]
  active_incidents: OpsIncident[]
  recent_api_signals: OpsSignal[]
}

export interface ContextSectionBreakdown {
  name: string
  order: number
  is_dynamic: boolean
  chars: number
  tokens_est: number
}

export interface ContextSessionInspect {
  session_id: string
  events_count: number
  requests_count: number
  compactions_count: number
  latest_prefix_hash: string
  unique_prefix_hashes: number
  total_tokens_est: number
  sections: ContextSectionBreakdown[]
  derived_messages_count: number
  derived_preview: Array<{ role: string; content: string }>
}

export interface ContextCompactResponse {
  session_id: string
  compacted: boolean
  summary: string
  compacted_events: number
  tokens_saved_est: number
}

export interface CopilotToolSpec {
  name: string
  category: string
  description: string
  parameters: Record<string, string>
  is_write: boolean
}

export interface CopilotToolTrace {
  tool: string
  args: Record<string, unknown>
  ok: boolean
  verified?: boolean
  verification_detail?: string
  summary: string
  data?: Record<string, unknown> | null
  error?: string | null
}

export interface CopilotMessage {
  role: 'user' | 'assistant'
  content: string
  tool_calls?: CopilotToolTrace[]
  ts?: string
}

export interface CopilotSessionSummary {
  session_id: string
  title: string
  created_at: string
  updated_at: string
  message_count: number
  latest_prefix_hash: string
  compactions_count: number
  total_tokens_est: number
}

export interface CopilotSessionDetail extends CopilotSessionSummary {
  messages: CopilotMessage[]
  context: ContextSessionInspect
}

export interface CopilotTurnResponse {
  session_id: string
  reply: string
  tool_calls: CopilotToolTrace[]
  context: ContextSessionInspect
}

export interface WorkbenchSummary {
  copilot: {
    sessions_count: number
    messages_count: number
    tools_count: number
  }
  context: {
    sessions_count: number
    total_tokens_est: number
    compactions_count: number
  }
  ops: {
    services_total: number
    pending_approvals_count: number
    active_incidents_count: number
    executions_total: number
  }
  api_studio: {
    projects_count: number
    operations_count: number
    runs_count: number
  }
  activity: {
    total?: number
    completed?: number
    failed?: number
    pass_rate?: number
    total_tokens_in?: number
    total_tokens_out?: number
  }
}
