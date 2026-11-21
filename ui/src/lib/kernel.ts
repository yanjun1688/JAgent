/**
 * v8 vocabulary, mirrored from the Python contract.
 *
 * The UI never invents a status word: run status comes from `/runs/{id}`,
 * step status comes from `run.steps`, and event types come from the log.
 * These helpers only translate those words into human labels and lamp tones.
 */

import type { DeliveryView, RunView, ServerEvent } from './api'

export type Tone = 'off' | 'ok' | 'warn' | 'bad' | 'flow' | 'human' | 'live'

const RUN_STATUS_LABEL: Record<string, string> = {
  planning: '准备中',
  running: '执行中',
  needs_input: '等你补充',
  waiting_human: '等待你确认',
  completed: '已完成',
  failed: '失败',
  cancelled: '已取消',
}

const RUN_STATUS_TONE: Record<string, Tone> = {
  planning: 'warn',
  running: 'flow',
  needs_input: 'warn',
  waiting_human: 'human',
  completed: 'ok',
  failed: 'bad',
  cancelled: 'off',
}

export function runStatusLabel(status: string | null | undefined): string {
  if (!status) return '空闲'
  return RUN_STATUS_LABEL[status] ?? status
}

export function runStatusTone(status: string | null | undefined): Tone {
  if (!status) return 'off'
  return RUN_STATUS_TONE[status] ?? 'off'
}

const STEP_STATUS_LABEL: Record<string, string> = {
  pending: '待执行',
  running: '执行中',
  passed: '已通过',
  failed: '失败',
  skipped: '已跳过',
  stale: '需要重跑',
}

const STEP_STATUS_TONE: Record<string, Tone> = {
  pending: 'off',
  running: 'warn',
  passed: 'ok',
  failed: 'bad',
  skipped: 'off',
  stale: 'warn',
}

export function stepStatusLabel(status: string | null | undefined): string {
  if (!status) return '未知'
  return STEP_STATUS_LABEL[status] ?? status
}

export function stepStatusTone(status: string | null | undefined): Tone {
  if (!status) return 'off'
  return STEP_STATUS_TONE[status] ?? 'off'
}

const EVENT_LABEL: Record<string, string> = {
  'turn.received': '收到一条输入',
  'intent.routed': '理解你的意图',
  'intent.confirmed': '意图已确认',
  'clarify.asked': '向你提问',
  'slot.updated': '补充了信息',
  'turn.ended': '这一轮结束',
  'plan.proposed': '生成执行计划',
  'plan.rejected': '计划没有通过检查',
  'gate.checked': '合规检查',
  'plan.frozen': '计划已锁定',
  'plan.amended': '调整计划',
  'step.state_changed': '步骤状态变化',
  'step.started': '开始执行步骤',
  'step.finished': '步骤执行完成',
  'artifact.written': '写入产物',
  'step.verified': '步骤校验完成',
  'step.fingerprinted': '记录步骤指纹',
  'env.fingerprinted': '记录环境指纹',
  'run.transition_rejected': '拒绝了一次非法状态变更',
  'failure.classified': '归类失败原因',
  'budget.consumed': '消耗额度',
  'approval.requested': '等待你确认',
  'approval.received': '收到你的决定',
  'approval.resolved': '确认已生效',
  'run.suspended': '暂停等待',
  'run.resumed': '继续执行',
  'step.invalidated': '步骤需要重跑',
  'run.started': '任务开始',
  'run.completed': '任务完成',
  'run.failed': '任务失败',
  'run.cancelled': '任务已取消',
  'report.rendered': '整理结果',
  'advice.delivered': '给出建议',
  'memory.proposed': '提议记住一条',
  'memory.resolved': '记忆处理完毕',
  'model.called': '调用模型',
}

const EVENT_TONE: Record<string, Tone> = {
  'plan.rejected': 'bad',
  'failure.classified': 'bad',
  'run.failed': 'bad',
  'run.transition_rejected': 'bad',
  'approval.requested': 'human',
  'run.suspended': 'warn',
  'step.invalidated': 'warn',
  'clarify.asked': 'warn',
  'run.cancelled': 'off',
  'run.completed': 'ok',
  'step.verified': 'ok',
  'approval.resolved': 'ok',
  'model.called': 'flow',
  'artifact.written': 'flow',
}

export function eventLabel(type: string): string {
  return EVENT_LABEL[type] ?? '过程记录'
}

export function eventTone(type: string): Tone {
  return EVENT_TONE[type] ?? 'off'
}

/**
 * 行级灯色（payload 感知）：`step.verified` / `step.finished` 按类型是绿的，
 * 但校验没过 / 步骤执行失败时必须红——链路视图的「哪里出了问题」靠它点亮。
 */
export function eventRowTone(type: string, payload: Record<string, unknown>): Tone {
  if (type === 'step.verified' && payload.result === 'fail') return 'bad'
  if (type === 'step.finished' && payload.status === 'failed') return 'bad'
  return eventTone(type)
}

// --------------------------------------------------------------------------- //
// 数据流 lane（F1）：事件按管线分组，新事件到达时对应 lane 闪烁
// --------------------------------------------------------------------------- //

export interface Lane {
  id: string
  label: string
  sub: string
}

/** 七条管线：对话 → 模型 → 计划 → 步骤 → 闸门 → 运行 → 记忆。 */
export const LANES: Lane[] = [
  { id: 'turn', label: 'TURN', sub: '对话' },
  { id: 'model', label: 'MODEL', sub: '模型' },
  { id: 'plan', label: 'PLAN', sub: '计划' },
  { id: 'step', label: 'STEP', sub: '步骤' },
  { id: 'gate', label: 'GATE', sub: '闸门' },
  { id: 'run', label: 'RUN', sub: '运行' },
  { id: 'mem', label: 'MEM', sub: '记忆' },
]

const EVENT_LANE: Record<string, string> = {
  'turn.received': 'turn',
  'intent.routed': 'turn',
  'intent.confirmed': 'turn',
  'clarify.asked': 'turn',
  'slot.updated': 'turn',
  'turn.ended': 'turn',
  'model.called': 'model',
  'plan.proposed': 'plan',
  'plan.rejected': 'plan',
  'gate.checked': 'plan',
  'plan.frozen': 'plan',
  'plan.amended': 'plan',
  'step.started': 'step',
  'step.finished': 'step',
  'step.state_changed': 'step',
  'step.verified': 'step',
  'step.fingerprinted': 'step',
  'step.invalidated': 'step',
  'failure.classified': 'step',
  'budget.consumed': 'step',
  'artifact.written': 'step',
  'approval.requested': 'gate',
  'approval.received': 'gate',
  'approval.resolved': 'gate',
  'run.suspended': 'gate',
  'run.resumed': 'gate',
  'env.fingerprinted': 'run',
  'run.started': 'run',
  'run.completed': 'run',
  'run.failed': 'run',
  'run.cancelled': 'run',
  'run.transition_rejected': 'run',
  'report.rendered': 'run',
  'advice.delivered': 'run',
  'memory.proposed': 'mem',
  'memory.resolved': 'mem',
}

export function laneOf(type: string): string {
  return EVENT_LANE[type] ?? 'run'
}

// --------------------------------------------------------------------------- //
// 进程日志（L1）：级别 → 灯色/标签
// --------------------------------------------------------------------------- //

export function logLevelTone(level: string): Tone {
  switch (level) {
    case 'ERROR':
    case 'CRITICAL':
      return 'bad'
    case 'WARNING':
      return 'warn'
    case 'INFO':
      return 'flow'
    default:
      return 'off'
  }
}

// --------------------------------------------------------------------------- //
// 输出分级（宪法 v2 I3）：regime → 徽标文案与颜色
// --------------------------------------------------------------------------- //

const REGIME_BADGE: Record<string, { label: string; tone: Tone }> = {
  verified: { label: '已核验', tone: 'ok' },
  grounded: { label: '数字已核对', tone: 'flow' },
  unverified: { label: '未核验 · 模型观点', tone: 'warn' },
}

/** 徽标：未知字段返回 null（旧后端/缺失时宁可不显示，也不猜可信度）。 */
export function regimeBadge(regime: string | null | undefined): { label: string; tone: Tone } | null {
  if (!regime) return null
  return REGIME_BADGE[regime] ?? null
}

const CHECK_LABEL: Record<string, string> = {
  'numbers.grounded': '数字对账',
  'citations.grounded': '引用对账',
  'directives.absent': '无指令句',
}

/** 检查项短标签：没登记过的 id 原样显示，不猜含义。 */
export function checkLabel(id: string): string {
  return CHECK_LABEL[id] ?? id
}

const ERROR_LABEL: Record<string, string> = {
  not_found: '没找到',
  permission_denied: '没有权限',
  command_not_found: '命令不存在',
  invalid_args: '参数不对',
  sandbox_denied: '被沙箱拒绝',
  timeout: '超时',
  rate_limited: '被限流',
  upstream_5xx: '上游服务出错',
  connection_reset: '连接被重置',
  tool_exception: '工具异常',
  assertion_failed: '校验没通过',
  transient: '临时故障',
  assertion: '校验没通过',
  deterministic: '确定性失败',
  rejected_by_human: '你拒绝了这一步',
  wall_clock_exceeded: '超过时间预算',
  step_budget_exceeded: '超过步骤预算',
}

function readableReason(reason: string): string {
  const [head, ...rest] = reason.split(':')
  const label = ERROR_LABEL[head ?? '']
  if (!label) return reason
  return rest.length > 0 ? `${label}（${rest.join(':')}）` : label
}

/** One readable line for the event rows; never exposes a token or an id hash. */
export function eventDetail(type: string, payload: Record<string, unknown>): string {
  const step = typeof payload.step_id === 'string' ? payload.step_id : ''
  const to = typeof payload.to === 'string' ? payload.to : ''
  const reason = typeof payload.reason === 'string' ? payload.reason : ''

  if (type === 'step.state_changed') {
    return [step, stepStatusLabel(to)].filter(Boolean).join(' · ') || '步骤'
  }
  if (type === 'step.verified') {
    const result = payload.result === 'pass' ? '通过' : payload.result === 'fail' ? '未通过' : ''
    return [step, result].filter(Boolean).join(' · ')
  }
  if (type === 'step.started' || type === 'step.finished') {
    if (type === 'step.finished' && payload.status === 'failed') {
      const code = typeof payload.error_code === 'string' ? payload.error_code : ''
      return [step, ERROR_LABEL[code] ?? code].filter(Boolean).join(' · ') || step || '步骤'
    }
    return step || '步骤'
  }
  if (type === 'approval.requested') {
    const what = typeof payload.context === 'string' ? payload.context : ''
    return what || step || '等待确认'
  }
  if (type === 'failure.classified') {
    const code = typeof payload.error_code === 'string' ? payload.error_code : ''
    return [step, ERROR_LABEL[code] ?? code].filter(Boolean).join(' · ')
  }
  if (type === 'model.called') {
    const purpose = typeof payload.purpose === 'string' ? payload.purpose : ''
    const ms = typeof payload.duration_ms === 'number' ? Math.round(payload.duration_ms) : 0
    return [purpose, `${ms}ms`].filter(Boolean).join(' · ')
  }
  if (type === 'run.failed') {
    return reason ? readableReason(reason) : '任务没能完成'
  }
  if (type === 'run.started') {
    return '任务已创建'
  }
  if (type === 'run.completed') {
    return '所有步骤已收口'
  }
  if (type === 'run.cancelled') {
    return reason ? `取消：${reason}` : '任务已取消'
  }
  return step || reason
}

// --------------------------------------------------------------------------- //
// 任务链路五段叙事（P2）：run 作用域事件 → 受理/计划/执行/验收/交付。
//
// 事实边界（改这里之前必读）：
// - intent.routed / clarify.asked 是 turn 级事件，不进 run 流——所以第一段
//   是「受理」不是「理解」，UI 不编造没有数据支撑的说法；
// - 交付结论（advice.delivered / gate.checked / model.called）同样是 turn 级。
//   只有「当前对话」的 run 能从回复（ChatReply.delivery）拿到档位与退回原因；
//   历史 run 拿不到，只显示终态事实。拿不到就少说，不猜。
// --------------------------------------------------------------------------- //

/** 五段固定骨架：每段一行人话 + 一盏灯，过程事件收进二级展开。 */
const STAGE_LABELS = [
  { id: 'accept', label: '受理' },
  { id: 'plan', label: '计划' },
  { id: 'exec', label: '执行' },
  { id: 'check', label: '验收' },
  { id: 'deliver', label: '交付' },
] as const

/** run 作用域事件 → 所属段；未知类型收进执行段，不丢事实。 */
const EVENT_STAGE: Record<string, string> = {
  'run.started': 'accept',
  'env.fingerprinted': 'accept',
  'plan.frozen': 'plan',
  'plan.amended': 'plan',
  'plan.rejected': 'plan',
  'step.state_changed': 'exec',
  'step.started': 'exec',
  'step.finished': 'exec',
  'artifact.written': 'exec',
  'approval.requested': 'exec',
  'approval.received': 'exec',
  'approval.resolved': 'exec',
  'run.suspended': 'exec',
  'run.resumed': 'exec',
  'budget.consumed': 'exec',
  'failure.classified': 'exec',
  'step.invalidated': 'exec',
  'step.verified': 'check',
  'step.fingerprinted': 'check',
  'report.rendered': 'deliver',
  'run.completed': 'deliver',
  'run.failed': 'deliver',
  'run.cancelled': 'deliver',
  'run.transition_rejected': 'deliver',
  // turn 级事件今天不进 run 流；万一出现，收进交付段。
  'advice.delivered': 'deliver',
  'gate.checked': 'deliver',
  'model.called': 'deliver',
  'memory.proposed': 'deliver',
  'memory.resolved': 'deliver',
}

export function stageOf(type: string): string {
  return EVENT_STAGE[type] ?? 'exec'
}

export interface StageNarrative {
  id: string
  label: string
  /** 这一段的一句话结论（给人看的）。 */
  summary: string
  tone: Tone
  /** 段内最后一条事件的时间（秒）；空段为 null。 */
  at: number | null
  /** 段内全部事件（展开后逐行显示）。 */
  events: ServerEvent[]
  /** 段内失败事件：段折叠时也直接亮红，不许失败被折进抽屉里。 */
  bad: ServerEvent[]
}

/** 退回安全模板的原因 → 人话（与 report_delivery.py 的 reason 词表对齐）。 */
const FALLBACK_LABEL: Record<string, string> = {
  model_unavailable: '模型服务没有响应',
  draft_empty: '模型没有产出总结',
  directive: '总结含指令性表述',
  cancelled: '任务已取消',
  reply_blocked: '回复被安全检查拦下',
}

/** gate 违规码 → 人话（与 gate/rules.py 的 rule_id 对齐）。 */
const ADVICE_CODE_LABEL: Record<string, string> = {
  ADVICE_NO_CITATION: '建议缺少引用',
  ADVICE_CITATION_UNRESOLVED: '引用解析不到',
  ADVICE_EVIDENCE_INCOMPLETE: '取数声明未满足',
}

/**
 * 交付结论 → 一句人话。这是「为什么只回复了步骤」的答案所在：
 * 超时/对账未过/含指令句都各有各的说法，不再让用户对着模板猜。
 * 没有 delivery（历史 run）返回 null——少说，不猜。
 */
export function deliverySentence(delivery: DeliveryView | null | undefined): string | null {
  if (!delivery) return null
  const badge = regimeBadge(delivery.regime)
  const reason = typeof delivery.fallback?.reason === 'string' ? delivery.fallback.reason : ''

  if (delivery.fallback?.bool === true) {
    if (reason === 'cancelled') return '任务已取消 · 按取消口径收尾'
    const [head, ...rest] = reason.split(':')
    const label = FALLBACK_LABEL[head ?? ''] ?? ADVICE_CODE_LABEL[head ?? ''] ?? reason
    const tail = rest.length > 0 ? `（${rest.join(':')}）` : ''
    return `已退回安全模板 · ${label}${tail}；想要完整总结可以重试`
  }
  if (reason.startsWith('prose_numbers')) {
    const numbers = reason.slice('prose_numbers:'.length).split(',').filter(Boolean)
    const shown = numbers.slice(0, 4).join('、')
    const more = numbers.length > 4 ? ` 等 ${numbers.length} 个` : ''
    return `模型总结已照常交付 · 手写数字未核对（${shown}${more}）· 徽标「未核验」`
  }
  if (reason.startsWith('slots_unresolved') || reason.startsWith('artifact_unresolved')) {
    return '模型总结已照常交付 · 部分槽位缺数据 · 徽标「未核验」'
  }
  if (delivery.regime === 'grounded') return `模型总结已交付 · ${badge?.label ?? '数字已核对'}`
  if (delivery.regime === 'verified') return '已按系统模板交付'
  return badge ? `已交付 · ${badge.label}` : null
}

/** 逐步取「最后一次」的值：步骤会重试，最终态才是事实。 */
function latestStepField(events: ServerEvent[], type: string, field: string): Map<string, string> {
  const latest = new Map<string, string>()
  for (const event of events) {
    if (event.type !== type) continue
    const stepId = event.payload.step_id
    const value = event.payload[field]
    if (typeof stepId === 'string' && stepId && typeof value === 'string') latest.set(stepId, value)
  }
  return latest
}

function planStepCount(event: ServerEvent | null): number | null {
  if (!event) return null
  const steps = (event.payload.plan as { steps?: unknown[] } | undefined)?.steps
  return Array.isArray(steps) && steps.length > 0 ? steps.length : null
}

function lastFailReason(events: ServerEvent[]): string {
  for (let index = events.length - 1; index >= 0; index -= 1) {
    const event = events[index]
    if (event.type === 'run.failed' && typeof event.payload.reason === 'string') {
      return readableReason(event.payload.reason)
    }
  }
  return '原因见过程明细'
}

/**
 * 五段叙事派生：纯函数，输入 run 作用域事件 + run 视图 + 当前对话的
 * delivery，输出每段的灯色与一句话结论。不发明状态：每句话都能指到
 * 产生它的事件。
 */
export function buildStages(
  events: ServerEvent[],
  run: RunView | null,
  delivery: DeliveryView | null,
): StageNarrative[] {
  const buckets = new Map<string, ServerEvent[]>()
  for (const stage of STAGE_LABELS) buckets.set(stage.id, [])
  for (const event of events) buckets.get(stageOf(event.type))?.push(event)

  const planBucket = buckets.get('plan') ?? []
  const frozen = [...planBucket].reverse().find((e) => e.type === 'plan.frozen') ?? null
  const totalSteps = planStepCount(frozen) ?? run?.steps.length ?? 0
  const finished = latestStepField(events, 'step.finished', 'status')
  const verified = latestStepField(events, 'step.verified', 'result')
  const passCount = [...verified.values()].filter((value) => value === 'pass').length
  const failCount = verified.size - passCount
  const approvals = events.filter((event) => event.type === 'approval.requested').length
  const classified = events.filter((event) => event.type === 'failure.classified').length
  const amended = planBucket.some((event) => event.type === 'plan.amended')
  const execFailed = [...finished.values()].some((value) => value === 'failed')
  const status = run?.status ?? ''
  // 事件是真相：终态先看事件流（run.failed 落账即生效，不等 run 视图投影）。
  const terminalEvent = [...events]
    .reverse()
    .find((event) => event.type === 'run.completed' || event.type === 'run.failed' || event.type === 'run.cancelled')
  const eventStatus =
    terminalEvent?.type === 'run.failed'
      ? 'failed'
      : terminalEvent?.type === 'run.cancelled'
        ? 'cancelled'
        : terminalEvent
          ? 'completed'
          : ''
  const terminal = eventStatus !== '' || status === 'completed' || status === 'failed' || status === 'cancelled'
  const sentence = deliverySentence(delivery)

  return STAGE_LABELS.map(({ id, label }) => {
    const bucket = buckets.get(id) ?? []
    const bad = bucket.filter((event) => eventRowTone(event.type, event.payload) === 'bad')
    const at = bucket.length > 0 ? bucket[bucket.length - 1].at : null
    let summary = '—'
    let tone: Tone = 'off'

    if (id === 'accept') {
      if (bucket.length > 0) {
        summary = '任务已受理'
        tone = 'ok'
      }
    } else if (id === 'plan') {
      if (bucket.length > 0) {
        if (bad.length > 0) {
          summary = '计划没有通过检查'
          tone = 'bad'
        } else if (amended) {
          summary = `计划已修复 · ${totalSteps} 步`
          tone = 'warn'
        } else {
          summary = `计划已锁定 · ${totalSteps} 步`
          tone = 'ok'
        }
      }
    } else if (id === 'exec') {
      if (bucket.length > 0) {
        const parts = [`已执行 ${finished.size}/${totalSteps || finished.size} 步`]
        if (approvals > 0) parts.push(`${approvals} 次人工确认`)
        summary = parts.join(' · ')
        tone = execFailed || classified > 0 ? 'bad' : terminal ? 'ok' : 'flow'
      }
    } else if (id === 'check') {
      if (verified.size > 0) {
        if (failCount > 0) {
          summary = `未通过校验 ${failCount} 步`
          tone = 'bad'
        } else {
          summary = `通过校验 ${passCount}/${verified.size}`
          tone = 'ok'
        }
      }
    } else {
      // 交付段：终态事件优先（落账即生效），其次对话的 delivery 结论，最后 run 视图。
      const effective = eventStatus || status
      if (effective === 'failed') {
        summary = `任务失败 · ${lastFailReason(events)}`
        tone = 'bad'
      } else if (effective === 'cancelled') {
        summary = '任务已取消'
        tone = 'off'
      } else if (sentence) {
        summary = sentence
        tone = delivery?.fallback?.bool === true || delivery?.regime === 'unverified' ? 'warn' : 'ok'
      } else if (effective === 'completed') {
        summary = `任务完成${run?.summary ? ` · ${run.summary}` : ''}`
        tone = 'ok'
      } else if (bucket.length > 0 || events.length > 0) {
        summary = '执行完成后交付总结'
        tone = 'flow'
      }
    }

    return { id, label, summary, tone, at, events: bucket, bad }
  })
}
