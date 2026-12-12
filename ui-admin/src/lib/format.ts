const timeFormatter = new Intl.DateTimeFormat('zh-CN', {
  month: '2-digit',
  day: '2-digit',
  hour: '2-digit',
  minute: '2-digit',
  hour12: false,
})

const dateFormatter = new Intl.DateTimeFormat('zh-CN', {
  year: 'numeric',
  month: '2-digit',
  day: '2-digit',
  hour: '2-digit',
  minute: '2-digit',
  hour12: false,
})

/** Epoch seconds -> `12-05 14:03`. */
export function formatTime(at?: number | null): string {
  if (!at) return '—'
  return timeFormatter.format(new Date(at * 1000))
}

/** Epoch seconds -> `2026-12-05 14:03`. */
export function formatDateTime(at?: number | null): string {
  if (!at) return '—'
  return dateFormatter.format(new Date(at * 1000))
}

/** Seconds -> `1m 23s` / `12.4s`. */
/** 毫秒 → 人读：步骤耗时这类小数值用它，别拿秒函数换算。 */
export function formatMillis(value?: number | null): string {
  if (value === null || value === undefined) return '—'
  if (value < 1000) return `${value}ms`
  if (value < 60_000) return `${(value / 1000).toFixed(1)}s`
  return `${Math.floor(value / 60_000)}m ${Math.round((value % 60_000) / 1000)}s`
}

export function formatDuration(seconds?: number | null): string {
  if (seconds === null || seconds === undefined) return '—'
  if (seconds < 1) return `${Math.round(seconds * 1000)}ms`
  if (seconds < 60) return `${seconds.toFixed(seconds < 10 ? 1 : 0)}s`
  const minutes = Math.floor(seconds / 60)
  const rest = Math.round(seconds % 60)
  if (minutes < 60) return `${minutes}m ${rest}s`
  const hours = Math.floor(minutes / 60)
  return `${hours}h ${minutes % 60}m`
}

export function formatPercent(value?: number | null): string {
  if (value === null || value === undefined) return '—'
  return `${Math.round(value * 100)}%`
}

const STATUS_LABEL: Record<string, string> = {
  completed: '完成',
  failed: '失败',
  passed: '已通过',
  skipped: '已跳过',
  cancelled: '已取消',
  planning: '规划中',
  running: '运行中',
  waiting_human: '待确认',
  needs_input: '待补充',
  answered: '已回答',
  queued: '排队中',
  pending: '等待中',
  active: '已启用',
  disabled: '已停用',
  invalid: '无效',
  ok: '正常',
}

export function statusLabel(status?: string | null): string {
  if (!status) return '—'
  return STATUS_LABEL[status] ?? status
}

export function isTerminal(status?: string | null): boolean {
  return status === 'completed' || status === 'failed' || status === 'cancelled'
}
