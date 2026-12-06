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
  /** 工具报告里的测试结论（passed/failed）；空 = 这次执行没有测试结论。 */
  test_verdict?: string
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

export interface TestReportAssertion {
  target: string
  op: string
  expected: unknown
  actual: unknown
  status: string
  reason: string
}

export interface TestReportStep {
  step_id: string
  method: string
  path: string
  status: number
  error: string
  assertions: TestReportAssertion[]
  status_verdict?: string
}

export interface TestReport {
  found: boolean
  reason?: string
  artifact_id?: string
  plan_id?: string
  status_verdict?: string
  summary?: string
  test_run_id?: string
  steps?: TestReportStep[]
  run_id?: string
}

// --------------------------------------------------------------------------- //
// 进程日志（D-036：运维观测，不是事件）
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

export interface StandardAssertion {
  predicate: string
  step_id: string
  field: string
  expected: unknown
  /** 绑接口（"GET /api/v1/products"）；与 step_id 二选一。 */
  operation?: string
}

export interface StandardRow {
  standard_id: string
  env_id: string
  scene: string
  business: string
  assertion: StandardAssertion
  source_run_id: string
  note: string
  status: string
  /** 可选关联路径（W5 裁决 A）：知识档案章节按它自动引用本标准。 */
  path: string
  reason?: string
}

export interface StandardsPage {
  standards: StandardRow[]
}

export interface StandardUpsert {
  standard_id: string
  env_id: string
  scene: string
  business: string
  assertion: StandardAssertion
  source_run_id: string
  note: string
  path: string
  /** 编辑时可显式切状态（active/disabled）；缺省 = 保持原状态。 */
  status?: string | null
}

export interface StandardVerdict {
  standard_id: string
  scene: string
  business: string
  verdict: string
  detail: string
}

/** 从接口文档推导的候选标准：用户只确认，不写断言。 */
export interface StandardCandidate {
  standard_id: string
  scene: string
  business: string
  operation: string
  kind: string
  /** true = 写操作，会真实改变被测环境。 */
  write: boolean
  assertion: StandardAssertion
}

export interface StandardCandidatesPage {
  candidates: StandardCandidate[]
}

export interface StandardBulkResult {
  created: string[]
  skipped: string[]
  failed: Array<{ standard_id: string; reason: string }>
}

// ---------------------------------------------------------------------------
// 判定标准（文档）+ 按文档判定（LLM）
// ---------------------------------------------------------------------------

export interface StandardDoc {
  name: string
  title: string
  content?: string
  chars?: number
  updated_at?: string
}

export interface StandardDocsPage {
  docs: StandardDoc[]
}

export interface AssessmentVerdict {
  document: string
  expectation: string
  outcome: 'pass' | 'fail' | 'undecidable'
  reason: string
  evidence: string
}

export interface Assessment {
  found_docs: boolean
  run_id: string
  overall: 'pass' | 'fail' | 'undecidable'
  summary: string
  verdicts: AssessmentVerdict[]
  documents: string[]
  generated_at: string
}

export interface AssessmentPage {
  found: boolean
  run_id: string
  assessment?: Assessment
}

export interface StandardsReportView {
  run_id: string
  verdicts: StandardVerdict[]
}

/** 签发账本（append-only，数据根文件；损坏时 API 返回 409，不静默当空账本）。 */
export interface VerdictLedgerEntry {
  standard_id: string
  decision: string
  reason: string
}

export interface VerdictLedgerRecord {
  run_id: string
  at: string
  entries: VerdictLedgerEntry[]
}

/** 重跑差异三态：只列差异，不判断原因。 */
export interface StandardsDiff {
  passed: string[]
  new_failures: string[]
  invalidated: string[]
}

/** 导出投影（M6/W4）：一页结论 + 五段式证据包（markdown 文本，已脱敏）。 */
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

export interface SpecMeta {
  spec_id: string
  name: string
  env_id: string
  format: string
  sha256: string
  operation_count: number
  summary?: {
    title?: string
    version?: string
    description?: string
    base_path?: string
    server_urls?: string[]
  }
  business_rules_file?: string
}

export interface SpecsPage {
  specs: SpecMeta[]
}

export interface OperationView {
  operation_id: string
  original_operation_id?: string
  method: string
  path: string
  summary?: string
  parameters?: Array<Record<string, unknown>>
  request_schema?: Record<string, unknown> | null
  responses?: Record<string, unknown>
  security?: unknown[]
}

export interface OperationsPage {
  operations: OperationView[]
}

export interface AssertionView {
  target: string
  op: string
  expected?: unknown
}

export interface PlanStep {
  id: string
  operation_id: string
  request: {
    method: string
    path: string
    query: Record<string, unknown>
    headers: Record<string, string>
    body: unknown
  }
  assertions: AssertionView[]
  extract: Record<string, string>
  depends_on: string[]
  gated: boolean
}

export interface TestPlan {
  plan_id: string
  name: string
  env_id: string
  spec_id: string
  status: string
  version: number
  steps: PlanStep[]
  tags: string[]
  provenance?: Record<string, unknown>
  created_at?: string
  updated_at?: string
}

export interface PlansPage {
  plans: Array<{
    plan_id: string
    name: string
    env_id: string
    spec_id: string
    status: string
    version: number
    updated_at?: string
  }>
}

export interface DesignResponse {
  plan: TestPlan
  warnings: string[]
  operation_count: number
}

export interface TestRunResult {
  step_id: string
  method: string
  path: string
  status: number
  elapsed_ms: number
  error: string
  assertions: Array<{
    target: string
    op: string
    expected: unknown
    actual: unknown
    status: string
    reason: string
  }>
  status_verdict: string
}

export interface TestRun {
  test_run_id: string
  plan_id: string
  plan_version: number
  env_id: string
  status: string
  started_at: string
  finished_at: string
  duration_ms: number
  results: TestRunResult[]
}

export interface TestRunsPage {
  test_runs: TestRun[]
}

// ---------------------------------------------------------------------------
// 结论（Verdict）：三个词 —— pass / fail / undecidable
// ---------------------------------------------------------------------------

/** 结论只有三个词；未知值在前端 fail-closed 到 undecidable。 */
export type VerdictOutcome = 'pass' | 'fail' | 'undecidable'

/** 谁判的：机器断言 / 标准库 / 人签字。 */
export type VerdictBasis = 'assertion' | 'standard' | 'human'

export interface VerdictSubject {
  env_id: string
  operation: string
  step_id: string
}

export interface VerdictExpectation {
  target: string
  op: string
  expected?: unknown
}

export interface VerdictItem {
  subject: VerdictSubject
  expectation: VerdictExpectation
  outcome: VerdictOutcome
  basis: VerdictBasis
  detail: string
  evidence: Record<string, unknown>
  /** 仅 basis=human：它解决的那条 undecidable 的 id。 */
  resolves: string | null
  at: string
  source: { kind: string; id: string; legacy?: boolean }
}

export interface VerdictGroup {
  key: string
  subject: VerdictSubject
  outcome: VerdictOutcome
  total: number
  pass: number
  fail: number
  undecidable: number
}

export interface VerdictRollup {
  outcome: VerdictOutcome
  total: number
  pass: number
  fail: number
  undecidable: number
  /** total=0 时的原因（"没有声明任何期望"）。 */
  reason?: string
  groups?: VerdictGroup[]
}

export interface VerdictPage {
  schema_version: number
  generated_at: string
  items: VerdictItem[]
  rollup: VerdictRollup
  truncated: number
  env_id?: string
  run_id?: string
}

export interface AiFinding {
  evidence?: string
  conclusion?: string
  confidence?: string
  title?: string
  business?: string
  risk?: string
}

export interface AiAnalysis {
  classification: string
  summary: string
  findings: AiFinding[]
}

export interface ExplainResult {
  explanation: {
    analysis: AiAnalysis
    test_run_id: string
    plan_id: string
  }
}

export interface RepairResult {
  repair: {
    analysis: AiAnalysis
    plan: TestPlan | null
    assertion_changes: Array<Record<string, unknown>>
    warnings: string[]
    test_run_id: string
  }
}

export interface ExploreResult {
  findings: AiFinding[]
  plan: TestPlan | null
  warnings: string[]
}

export const api = {
  health: () => request<{ ok: boolean }>('/healthz'),

  /** 测试平台：上传/解析 API 文档。 */
  listSpecs: () => request<SpecsPage>('/api/specs'),
  createSpec: (payload: {
    content: string
    name: string
    env_id: string
    format?: string | null
    business_rules?: string
  }) => post<{ status: string; spec: SpecMeta }>('/api/specs', payload),
  deleteSpec: (specId: string) => del<{ status: string }>(`/api/specs/${encodeURIComponent(specId)}`),
  specOperations: (specId: string) =>
    request<OperationsPage>(`/api/specs/${encodeURIComponent(specId)}/operations`),
  businessRules: (specId: string) =>
    request<{ business_rules: string }>(`/api/specs/${encodeURIComponent(specId)}/business-rules`),
  /** 从接口文档推导候选标准（用户确认后落库）。 */
  specStandardCandidates: (specId: string) =>
    request<StandardCandidatesPage>(`/api/specs/${encodeURIComponent(specId)}/standard-candidates`),
  addStandardsBulk: (specId: string, candidates: StandardCandidate[]) =>
    post<StandardBulkResult>('/api/standards/bulk', { spec_id: specId, candidates }),

  /** 判定标准 = 文档：写人话，执行后由 AI 按文档判断。 */
  listStandardDocs: () => request<StandardDocsPage>('/api/standard-docs'),
  getStandardDoc: (name: string) =>
    request<{ doc: StandardDoc }>(`/api/standard-docs/${encodeURIComponent(name)}`),
  saveStandardDoc: (name: string, content: string) =>
    put<{ status: string; doc: StandardDoc }>(`/api/standard-docs/${encodeURIComponent(name)}`, { content }),
  deleteStandardDoc: (name: string) =>
    del<{ status: string }>(`/api/standard-docs/${encodeURIComponent(name)}`),
  assessRun: (runId: string) =>
    post<Assessment>(`/api/runs/${encodeURIComponent(runId)}/assess`, {}),
  runAssessment: (runId: string) =>
    request<AssessmentPage>(`/api/runs/${encodeURIComponent(runId)}/assessment`),
  updateBusinessRules: (specId: string, businessRules: string) =>
    put<{ status: string; spec: SpecMeta }>(`/api/specs/${encodeURIComponent(specId)}/business-rules`, {
      business_rules: businessRules,
    }),

  /** AI 只产出 draft；保存后仍需 approve 才能 run。 */
  designPlan: (specId: string, intent: string) =>
    post<DesignResponse>('/api/test-plans/design', { spec_id: specId, intent }),
  listPlans: () => request<PlansPage>('/api/test-plans'),
  createPlan: (specId: string, plan: TestPlan) =>
    post<{ status: string; plan: TestPlan }>('/api/test-plans', { spec_id: specId, plan }),
  getPlan: (planId: string) =>
    request<{ plan: TestPlan }>(`/api/test-plans/${encodeURIComponent(planId)}`),
  approvePlan: (planId: string) =>
    post<{ status: string; plan: TestPlan }>(`/api/test-plans/${encodeURIComponent(planId)}/approve`, {}),
  deletePlan: (planId: string) =>
    del<{ status: string }>(`/api/test-plans/${encodeURIComponent(planId)}`),
  runPlan: (planId: string, approveWrites = false) =>
    post<{ test_run: TestRun }>(`/api/test-plans/${encodeURIComponent(planId)}/run`, {
      approve_writes: approveWrites,
    }),
  listTestRuns: () => request<TestRunsPage>('/api/test-runs'),

  /** 结论出口：标准求值 + 人签发 + 旧 TestRun 的统一读模型。 */
  verdicts: (params?: { envId?: string; runId?: string; limit?: number }) => {
    const query = new URLSearchParams()
    if (params?.envId) query.set('env_id', params.envId)
    if (params?.runId) query.set('run_id', params.runId)
    if (params?.limit) query.set('limit', String(params.limit))
    const suffix = query.toString()
    return request<VerdictPage>(`/api/verdicts${suffix ? `?${suffix}` : ''}`)
  },  getTestRun: (testRunId: string) =>
    request<{ test_run: TestRun }>(`/api/test-runs/${encodeURIComponent(testRunId)}`),
  explainTestRun: (testRunId: string) =>
    post<ExplainResult>(`/api/test-runs/${encodeURIComponent(testRunId)}/explain`, {}),
  repairTestRun: (testRunId: string) =>
    post<RepairResult>(`/api/test-runs/${encodeURIComponent(testRunId)}/repair`, {}),
  explore: (specId: string, intent: string) =>
    post<ExploreResult>('/api/explore', { spec_id: specId, intent }),

  /** One conversational turn. `answers` fills the question asked last time. */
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

  /** 标准库（M5/W3）：CRUD + 求值投影 + 签发留痕。命中是评估事实，非验证。 */
  listStandards: () => request<StandardsPage>('/api/standards'),
  addStandard: (payload: StandardUpsert) => post<{ status: string }>('/api/standards', payload),
  updateStandard: (standardId: string, payload: StandardUpsert) =>
    put<{ status: string }>(`/api/standards/${encodeURIComponent(standardId)}`, payload),
  deleteStandard: (standardId: string) =>
    del<{ status: string }>(`/api/standards/${encodeURIComponent(standardId)}`),
  evaluateRunStandards: (runId: string) =>
    request<StandardsReportView>(`/api/runs/${encodeURIComponent(runId)}/standards`),
  signVerdicts: (runId: string, entries: VerdictLedgerEntry[]) =>
    post<{ status: string }>('/api/standards/verdicts', { run_id: runId, entries }),
  listVerdicts: () => request<{ verdicts: VerdictLedgerRecord[] }>('/api/standards/verdicts'),
  compareStandards: (current: string, previous: string) =>
    request<StandardsDiff>(
      `/api/standards/compare?current=${encodeURIComponent(current)}&previous=${encodeURIComponent(previous)}`,
    ),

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

  /** 逐条证据：test.run 写进产物的测试报告。 */
  runTestReport: (runId: string) =>
    request<TestReport>(`/api/runs/${encodeURIComponent(runId)}/test-report`),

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
