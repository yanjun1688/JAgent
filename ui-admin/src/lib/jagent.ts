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

export type ChatStatus = 'needs_input' | 'answered' | 'waiting_human'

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
}

export interface DeliveryView {
  /** 代码写的事实块。 */
  facts?: string
  /** 模型写的解读；可为空。 */
  interpretation?: string
  /** 只表达"模型没给出话"这一类降级。 */
  fallback?: { bool?: boolean; reason?: string }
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

/** One fact from the append-only log. No token ever reaches this type. */
export interface ServerEvent {
  seq: number
  type: string
  at: number
  payload: Record<string, unknown>
}

export interface EventsPage {
  events: ServerEvent[]
  next_seq: number
}

/** One row of the run timeline: the backend already turned events into words. */
export interface TimelineItem {
  seq: number
  at: number
  phase: string
  phase_label: string
  title: string
  detail: string
  status: string
  step_id: string | null
  node: boolean
  index?: number
  /** Raw tool observations for `step.finished` items; rendered by ToolOutputCard. */
  raw_outputs?: Record<string, string> | null
  raw_truncated?: boolean
  /** D-062 verification kind for `step.verified` items. */
  verification?: string
}

export interface TimelineView {
  run_id: string
  verdict: string
  verification?: VerificationView
  step_statuses: Record<string, string>
  items: TimelineItem[]
  nodes: TimelineItem[]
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
  attempt: number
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
}

export interface FlowComponent {
  id: string
  label: string
  short: string
  group: string
  layer: string
}

export interface FlowTopology {
  groups: { id: string; label: string }[]
  components: FlowComponent[]
  phases: { id: string; label: string }[]
  invariants: string[]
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
  at: number
  seq: number
}

export interface SessionMessagesPage {
  messages: ConversationMessage[]
}

// --------------------------------------------------------------------------- //
// 指标（D-031 S2，纯派生）
// --------------------------------------------------------------------------- //

export interface PurposeTokens {
  calls: number
  tokens_in: number
  tokens_out: number
}

export interface SessionMetrics {
  turns: number
  runs: number
  verdicts: { completed: number; failed: number; cancelled: number }
  completion_rate: number | null
  human_interventions: number
  human_intervention_rate: number | null
  model_calls: number
  tokens_in: number
  tokens_out: number
  model_tokens_by_purpose: Record<string, PurposeTokens>
  repairs: number
  invalidations: number
  memory_proposed: number
  memory_confirmed: number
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
  args: Record<string, unknown>
  status: string
  attempts: number
  verified: string
  verification: string
  postcondition: string
  checks: VerifyCheck[]
  observations: Record<string, unknown>
  error_code: string | null
  failure: { class?: unknown; error_code?: unknown; reason?: unknown } | null
  invalidated: boolean
}

export interface VerifyView {
  run_id: string
  claimed: { verdict: string; fail_reason: string }
  verification: VerificationView
  execution_only_steps: string[]
  steps: VerifyStep[]
  model_calls: Array<Record<string, unknown>>
  invalidations: Array<{ step_id?: unknown; reason?: unknown }>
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
    readonly status: number,
  ) {
    super(detail)
    this.name = 'ApiError'
  }
}

const BASE = (import.meta.env.VITE_API_BASE as string | undefined) ?? ''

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

  if (!response.ok) {
    let detail = `${response.status} ${response.statusText}`
    try {
      const body = (await response.json()) as { message?: unknown; detail?: unknown }
      const message = body.message ?? body.detail
      if (message) detail = String(message)
    } catch {
      // A non-JSON refusal is still a refusal; keep the status line.
    }
    throw new ApiError(detail, response.status)
  }

  return (await response.json()) as T
}

const post = <T,>(path: string, body: unknown): Promise<T> =>
  request<T>(path, { method: 'POST', body: JSON.stringify(body) })

const put = <T,>(path: string, body: unknown): Promise<T> =>
  request<T>(path, { method: 'PUT', body: JSON.stringify(body) })

const del = <T,>(path: string): Promise<T> => request<T>(path, { method: 'DELETE' })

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
  headers: Record<string, string>
  tls_allow_self_signed: boolean
  note: string
  status: string
  /** 仅 invalid 行携带原因。 */
  reason?: string
}

export interface EnvironmentsPage {
  environments: EnvironmentRow[]
  active: string | null
}

export interface EnvironmentUpsert {
  env_id: string
  name: string
  base_url: string
  auth: EnvironmentAuth
  headers: Record<string, string>
  tls_allow_self_signed: boolean
  note: string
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

  /** Approve or reject the command the runtime is parked on. */
  decide: (runId: string, decision: Decision, comment = '') =>
    post<ChatReply>(`/runs/${encodeURIComponent(runId)}/decision`, { decision, comment }),

  /** Cancel a live run (D-028). Terminal runs answer 409. */
  cancel: (runId: string, reason = '') =>
    post<ChatReply>(`/runs/${encodeURIComponent(runId)}/cancel`, { reason }),

  getRun: (runId: string) => request<RunView>(`/runs/${encodeURIComponent(runId)}`),

  /** Newest first, already sorted by the runtime. */
  listRuns: (limit = 50) => request<RunsPage>(`/api/runs?limit=${limit}`),

  /** Incremental poll: pass the previous `next_seq` back in. */
  pollEvents: (runId: string, afterSeq = 0) =>
    request<EventsPage>(
      `/api/runs/${encodeURIComponent(runId)}/events?after_seq=${afterSeq}`,
    ),

  /** Events already folded into a readable chain plus star map nodes. */
  timeline: (runId: string) =>
    request<TimelineView>(`/api/runs/${encodeURIComponent(runId)}/timeline`),

  /** 运行台单快照（环/步骤/事件流/部件活跃度）；一次轮询只读一个端点。 */
  consoleView: (runId: string) =>
    request<ConsoleView>(`/api/runs/${encodeURIComponent(runId)}/console`),

  /** 部件拓扑是静态骨架，前端缓存一次。 */
  flowTopology: () => request<FlowTopology>('/api/flow/topology'),

  /** Sessions (D-034). New conversations register their stack on creation. */
  listSessions: () => request<SessionsPage>('/api/sessions'),
  createSession: () => post<{ session_id: string }>('/api/sessions', {}),
  /** 会话历史消息（只读投影）：刷新/切任务时把对话接回来。 */
  sessionMessages: (sessionId: string, limit = 200) =>
    request<SessionMessagesPage>(
      `/api/sessions/${encodeURIComponent(sessionId)}/messages?limit=${limit}`,
    ),

  /** 被测环境管理（M1/W1）：CRUD + 激活绑定。激活触发后端重建工具表。 */
  listEnvironments: () => request<EnvironmentsPage>('/api/environments'),
  addEnvironment: (payload: EnvironmentUpsert) => post<{ status: string }>('/api/environments', payload),
  updateEnvironment: (envId: string, payload: EnvironmentUpsert) =>
    put<{ status: string }>(`/api/environments/${encodeURIComponent(envId)}`, payload),
  deleteEnvironment: (envId: string) =>
    del<{ status: string }>(`/api/environments/${encodeURIComponent(envId)}`),
  activateEnvironment: (envId: string) =>
    post<{ status: string }>(`/api/environments/${encodeURIComponent(envId)}/activate`, {}),
  deactivateEnvironment: () => post<{ status: string }>('/api/environments/deactivate', {}),


  /** 导出（M6/W4）：终态 run 的一页结论与证据包。 */
  runExport: (runId: string) => request<RunExport>(`/api/runs/${encodeURIComponent(runId)}/export`),

  /** 知识档案（M7/W5）：读端点即投影再物化——资产地图 = 索引页 + 章节。 */
  knowledgePage: (envId?: string) =>
    request<KnowledgePage>(`/api/knowledge${envId ? `?env_id=${encodeURIComponent(envId)}` : ''}`),
  knowledgeChapter: (envId: string, name: string) =>
    request<{ env_id: string; file: string; content: string }>(
      `/api/knowledge/${encodeURIComponent(envId)}/${encodeURIComponent(name)}`,
    ),

  /** Session metrics projection (D-031 S2); empty `sessionId` = all. */
  sessionMetrics: (sessionId = '') =>
    request<SessionMetrics>(
      `/api/metrics/session${sessionId ? `?session_id=${encodeURIComponent(sessionId)}` : ''}`,
    ),

  /** Claimed vs evidence, side by side (D-032). */
  verifyRun: (runId: string) =>
    request<VerifyView>(`/api/runs/${encodeURIComponent(runId)}/verify`),


  /** Process log tail (D-036). `after=-1` returns the whole ring window. */
  pollLogs: (after: number) => request<LogsPage>(`/api/logs?after=${after}`),

  /** Skills (D-084): install/remove takes effect next turn; no restart. */
  listSkills: () => request<SkillsPage>('/api/skills'),
  addSkill: (repo: string, skill: string) =>
    post<{ status: string; skill: { name: string; description: string }; effect: string }>(
      '/api/skills',
      { repo, skill },
    ),
  removeSkill: (name: string) =>
    del<{ status: string; effect: string }>(`/api/skills/${encodeURIComponent(name)}`),

  /** Knowledge coverage: known chapters touched by this run. */
  knowledgeCoverage: (runId: string, envId?: string) =>
    request<KnowledgeCoverage>(
      `/api/knowledge/coverage?run_id=${encodeURIComponent(runId)}${envId ? `&env_id=${encodeURIComponent(envId)}` : ''}`,
    ),
}
