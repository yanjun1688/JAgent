import { useEffect, useMemo, useRef, useState } from 'react'
import { Pause, Play, Trash } from '@phosphor-icons/react'
import type { LogEntry, SessionMetrics } from '../lib/api'
import { api } from '../lib/api'
import { logLevelTone } from '../lib/kernel'
import { cx } from '../lib/cx'

const KEEP = 600

const LEVEL_ORDER: Record<string, number> = {
  DEBUG: 10,
  INFO: 20,
  WARNING: 30,
  ERROR: 40,
  CRITICAL: 50,
}

/** 访问线/健康检查/面板自己的轮询：这些不是"系统在做什么"，只是网线在响。 */
function isNoise(entry: LogEntry): boolean {
  const message = entry.message
  if (entry.logger.startsWith('uvicorn')) return true
  if (message.includes('/healthz')) return true
  if (message.includes('/api/metrics')) return true
  if (message.includes('/api/logs')) return true
  return /^(GET|POST|PUT|DELETE|PATCH) \//.test(message)
}

function isBusiness(entry: LogEntry): boolean {
  if (isNoise(entry)) return false
  return entry.logger.startsWith('jagent') || (LEVEL_ORDER[entry.level] ?? 0) >= LEVEL_ORDER.WARNING
}

function timeOf(at: number): string {
  const date = new Date(at * 1000)
  const pad = (value: number) => value.toString().padStart(2, '0')
  return `${pad(date.getHours())}:${pad(date.getMinutes())}:${pad(date.getSeconds())}`
}

function compact(value: number): string {
  if (value >= 100000) return `${Math.round(value / 1000)}k`
  if (value >= 10000) return `${(value / 1000).toFixed(1)}k`
  return String(value)
}

interface LogsPanelProps {
  sessionId: string
}

/**
 * Right column: what the system is doing, in its own words. The strip on top is
 * a session projection; the list below is the business chain only (access lines
 * are dropped by the runtime and filtered again here).
 */
export function LogsPanel({ sessionId }: LogsPanelProps) {
  const [logs, setLogs] = useState<LogEntry[]>([])
  const [paused, setPaused] = useState(false)
  const [metrics, setMetrics] = useState<SessionMetrics | null>(null)
  const [live, setLive] = useState(false)
  const bottomRef = useRef<HTMLDivElement>(null)
  const pausedRef = useRef(paused)
  pausedRef.current = paused

  useEffect(() => {
    const source = new EventSource('/api/logs/stream')
    source.onopen = () => setLive(true)
    source.onerror = () => setLive(false)
    source.onmessage = (message) => {
      try {
        const entry = JSON.parse(message.data) as LogEntry
        setLive(true)
        if (pausedRef.current) return
        setLogs((current) => [...current, entry].slice(-KEEP))
      } catch {
        // 一行坏数据不该打断整条流
      }
    }
    return () => source.close()
  }, [])

  useEffect(() => {
    let cancelled = false
    let timer: number | undefined
    const tick = async () => {
      try {
        const data = await api.sessionMetrics(sessionId)
        if (!cancelled) setMetrics(data)
      } catch {
        // 指标是装饰，读不到不打断日志
      }
      if (!cancelled) timer = window.setTimeout(tick, 10_000)
    }
    void tick()
    return () => {
      cancelled = true
      if (timer !== undefined) window.clearTimeout(timer)
    }
  }, [sessionId])

  const visible = useMemo(() => logs.filter(isBusiness).slice(-KEEP), [logs])

  useEffect(() => {
    if (!paused) bottomRef.current?.scrollIntoView({ block: 'end' })
  }, [visible, paused])

  const tokens = metrics ? metrics.tokens_in + metrics.tokens_out : 0
  const rate = metrics?.completion_rate

  return (
    <aside className="flex w-[26rem] shrink-0 flex-col border-l border-night-600 bg-night-900/60 xl:w-[30rem]">
      <div className="shrink-0 border-b border-night-600 px-4 py-2.5">
        <div className="flex flex-wrap items-baseline gap-x-3 gap-y-1 font-mono text-sm tabular-nums">
          <span className="text-text-tertiary">
            轮次 <span className="text-text-primary">{metrics?.turns ?? '—'}</span>
          </span>
          <span className="text-text-tertiary">
            任务 <span className="text-text-primary">{metrics?.runs ?? '—'}</span>
          </span>
          <span className="text-text-tertiary">
            完成率{' '}
            <span className="text-neon-cyan">
              {rate === null || rate === undefined ? '—' : `${Math.round(rate * 100)}%*`}
            </span>
          </span>
          <span className="text-text-tertiary">
            模型 <span className="text-text-primary">{metrics?.model_calls ?? '—'}</span>
          </span>
          <span className="text-text-tertiary">
            TOK <span className="text-text-primary">{compact(tokens)}</span>
          </span>
        </div>
        <p className="mt-1 font-mono text-[10px] text-text-tertiary">
          * 完成率 = 完成 / (完成 + 失败)，不含取消
        </p>
      </div>

      <div className="flex shrink-0 items-center gap-2 border-b border-night-600 px-4 py-1.5">
        <span
          className={cx(
            'h-1.5 w-1.5 rounded-full',
            live ? 'bg-neon-cyan' : 'bg-led-warn',
          )}
          aria-hidden
        />
        <span className="font-mono text-[10px] uppercase tracking-[0.16em] text-text-tertiary">
          {live ? 'LIVE · 业务链' : 'RECONNECTING'}
        </span>
        <button
          type="button"
          onClick={() => setPaused((value) => !value)}
          className="ml-auto flex items-center gap-1 border border-night-500 px-1.5 py-0.5 font-mono text-[10px] text-text-secondary transition-colors duration-200 hover:bg-night-700"
        >
          {paused ? <Play size={10} /> : <Pause size={10} />}
          {paused ? '继续' : '暂停'}
        </button>
        <button
          type="button"
          onClick={() => setLogs([])}
          className="flex items-center gap-1 border border-night-500 px-1.5 py-0.5 font-mono text-[10px] text-text-secondary transition-colors duration-200 hover:bg-night-700"
        >
          <Trash size={10} />
          清屏
        </button>
      </div>

      <div className="min-h-0 flex-1 overflow-auto px-3 py-2 font-mono text-xs leading-relaxed">
        {visible.length === 0 ? (
          <p className="px-1 py-2 text-text-tertiary">等系统说第一句话</p>
        ) : (
          visible.map((entry) => (
            <div key={entry.id} className="flex gap-2 py-0.5">
              <span className="shrink-0 text-text-tertiary">{timeOf(entry.at)}</span>
              <span className={cx('shrink-0 uppercase', logLevelTone(entry.level))}>{entry.level}</span>
              <span className="min-w-0 break-words text-text-secondary">{entry.message}</span>
            </div>
          ))
        )}
        <div ref={bottomRef} />
      </div>
    </aside>
  )
}
