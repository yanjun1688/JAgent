/**
 * v8 vocabulary, mirrored from the Python contract.
 *
 * The UI never invents a status word: run status comes from `/runs/{id}`,
 * step status comes from `run.steps`. These helpers only translate those
 * words into human labels and lamp tones.
 *
 * 旧左栏的「事件 → 五段叙事」翻译（eventDetail / buildStages / regime 徽标）
 * 已随星图改版与 D-061 删除；这里只保留仍在用的状态与日志级别映射。
 */

export type Tone = 'off' | 'ok' | 'warn' | 'bad' | 'flow' | 'human' | 'live'

const RUN_STATUS_LABEL: Record<string, string> = {
  planning: '准备中',
  running: '执行中',
  needs_input: '等你补充',
  waiting_human: '等待你确认',
  completed: '执行完成',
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

/** D-062: neutral evidence labels — never "verified/未核验" semantic tiers. */
const VERIFICATION_LABEL: Record<string, string> = {
  contract: '合同证据',
  execution_only: '仅执行成功',
  not_applicable: '未执行',
}

export function verificationLabel(value: string | null | undefined): string {
  if (!value) return '未执行'
  return VERIFICATION_LABEL[value] ?? value
}

/** 进程日志（L1）：级别 → 灯色。 */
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
