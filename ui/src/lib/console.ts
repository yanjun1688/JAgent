import type { Tone } from './kernel'

/**
 * 运行台的纯格式化。这里不判断业务，只把后端已经算好的事实变成字。
 * 事件语义、路由、审批态都在后端投影（jagent/flow.py / console.py）。
 */

export const TONE_TEXT: Record<Tone, string> = {
  off: 'text-text-tertiary',
  ok: 'text-led-ok',
  warn: 'text-led-warn',
  bad: 'text-led-bad',
  flow: 'text-led-flow',
  human: 'text-led-human',
  live: 'text-led-live',
}

export const TONE_LAMP: Record<Tone, string> = {
  off: 'lamp-off',
  ok: 'lamp-ok',
  warn: 'lamp-warn',
  bad: 'lamp-bad',
  flow: 'lamp-flow',
  human: 'lamp-human',
  live: 'lamp-live',
}

export function toneOf(value: string | null | undefined): Tone {
  switch (value) {
    case 'ok':
      return 'ok'
    case 'warn':
      return 'warn'
    case 'bad':
      return 'bad'
    case 'live':
      return 'live'
    case 'human':
      return 'human'
    case 'flow':
      return 'flow'
    default:
      return 'off'
  }
}

export function pad(value: number): string {
  return value.toString().padStart(2, '0')
}

/** epoch 秒 → 本地 HH:MM:SS。 */
export function fmtClock(at: number | null | undefined): string {
  if (!at) return '—'
  const date = new Date(at * 1000)
  return `${pad(date.getHours())}:${pad(date.getMinutes())}:${pad(date.getSeconds())}`
}

/** epoch 秒 → 本地 HH:MM:SS.mmm（流表用）。 */
export function fmtClockMs(at: number | null | undefined): string {
  if (!at) return '—'
  const date = new Date(at * 1000)
  return `${pad(date.getHours())}:${pad(date.getMinutes())}:${pad(date.getSeconds())}.${date
    .getMilliseconds()
    .toString()
    .padStart(3, '0')}`
}

/** 秒 → 12.4s / 1m 05s。 */
export function fmtDuration(seconds: number | null | undefined): string {
  if (seconds === null || seconds === undefined || seconds < 0) return '—'
  if (seconds < 60) return `${seconds.toFixed(1)}s`
  const total = Math.floor(seconds)
  return `${Math.floor(total / 60)}m ${pad(total % 60)}s`
}

/** epoch 秒差 → T+MM:SS（顶栏）。 */
export function fmtElapsed(startedAt: number, now: number): string {
  if (!startedAt) return 'T+00:00'
  const total = Math.max(0, Math.floor(now - startedAt))
  return `T+${pad(Math.floor(total / 60))}:${pad(total % 60)}`
}

export function fmtBytes(bytes: number | null | undefined): string {
  if (!bytes || bytes < 0) return '—'
  if (bytes < 1024) return `${bytes}B`
  return `${(bytes / 1024).toFixed(1)}K`
}

export function fmtDelta(ms: number | null | undefined): string {
  if (ms === null || ms === undefined) return '—'
  if (ms < 1000) return `${ms}ms`
  return `${(ms / 1000).toFixed(2)}s`
}

/** 步骤序号：CH01、CH02……（图的读法，不是新 ID）。 */
export function channelLabel(index: number): string {
  return `CH${(index + 1).toString().padStart(2, '0')}`
}
