import { useEffect, useMemo, useRef, useState } from 'react'
import { CaretDown, CaretUp, Pause, Play, Trash } from '@phosphor-icons/react'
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

function shortLogger(logger: string): string {
  return logger.replace(/^jagent\./, '')
}

interface LogsPanelProps {
  sessionId: string
  runId?: string | null
}

/**
 * 日志抽屉：全宽、可滚动、长消息可折叠。
 *
 * 旧实现是给三栏布局写的 `w-[30%]`；塞进 640px 抽屉后只剩 ~190px，
 * 右边一片空、正文被挤成一条。这里改成 `w-full`，每条日志两行：
 * 时间/级别/来源 + 正文（默认折叠 4 行）。
 */
export function LogsPanel({ sessionId, runId }: LogsPanelProps) {
  const [logs, setLogs] = useState<LogEntry[]>([])
  const [expanded, setExpanded] = useState<Set<number>>(new Set())
  const [paused, setPaused] = useState(false)
  // 默认看全量：SSE 是全局进程日志，默认按当前任务过滤在旧 run 上会直接空白。
  const [taskOnly, setTaskOnly] = useState(false)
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

  const visible = useMemo(() => {
    const business = logs.filter(isBusiness)
    if (!taskOnly || !runId) return business.slice(-KEEP)
    // 日志行不是结构化事件：能归属到当前任务的只有带 run= / session= 的行；
    // 无归属的模型调用在「全部日志」里看（避免把别的会话的链路混进来）。
    return business
      .filter((entry) => entry.message.includes(runId) || entry.message.includes(`session=${sessionId}`))
      .slice(-KEEP)
  }, [logs, taskOnly, runId, sessionId])

  useEffect(() => {
    if (!paused) bottomRef.current?.scrollIntoView({ block: 'end' })
  }, [visible, paused])

  const tokens = metrics ? metrics.tokens_in + metrics.tokens_out : 0
  const rate = metrics?.completion_rate

  function toggle(id: number) {
    setExpanded((current) => {
      const next = new Set(current)
      if (next.has(id)) next.delete(id)
      else next.add(id)
      return next
    })
  }

  return (
    <section className="flex h-full min-h-0 w-full flex-col bg-night-900">
      <div className="shrink-0 border-b border-night-500 px-4 py-2.5">
        <div className="flex flex-wrap items-baseline gap-x-4 gap-y-1 font-mono text-xs tabular-nums">
          <span className="text-text-tertiary">
            轮次 <span className="text-text-primary">{metrics?.turns ?? '—'}</span>
          </span>
          <span className="text-text-tertiary">
            任务 <span className="text-text-primary">{metrics?.runs ?? '—'}</span>
          </span>
          <span className="text-text-tertiary">
            完成率 <span className="text-led-ok">{rate === null || rate === undefined ? '—' : `${Math.round(rate * 100)}%*`}</span>
          </span>
          <span className="text-text-tertiary">
            模型 <span className="text-text-primary">{metrics?.model_calls ?? '—'}</span>
          </span>
          <span className="text-text-tertiary">
            TOK <span className="text-text-primary">{compact(tokens)}</span>
          </span>
        </div>
        <p className="mt-1 text-xs text-text-tertiary">
          * 完成率 = 完成 / (完成 + 失败)，不含取消 · 指标为本会话；日志是全局进程流（可切「当前任务」）
        </p>
      </div>

      <div className="flex shrink-0 items-center gap-2 border-b border-night-500 px-4 py-1.5">
        <span className={cx('h-1.5 w-1.5 rounded-full', live ? 'bg-led-ok' : 'bg-led-warn')} aria-hidden />
        <span className="text-xs text-text-tertiary">
          {live ? `LIVE · ${taskOnly && runId ? '当前任务' : '全部日志'}` : 'RECONNECTING'}
        </span>
        <button
          type="button"
          onClick={() => setTaskOnly((value) => !value)}
          disabled={!runId}
          title={runId ? '只显示带本次 run / 当前会话标记的日志行' : '还没有任务，只能看全部日志'}
          className="ml-auto flex items-center gap-1 border border-night-500 px-2 py-0.5 text-xs text-text-secondary transition-colors duration-200 hover:text-text-primary disabled:cursor-not-allowed disabled:opacity-50"
        >
          {taskOnly && runId ? '当前任务' : '全部'}
        </button>
        <button
          type="button"
          onClick={() => setPaused((value) => !value)}
          className="flex items-center gap-1 border border-night-500 px-2 py-0.5 text-xs text-text-secondary transition-colors duration-200 hover:text-text-primary"
        >
          {paused ? <Play size={11} /> : <Pause size={11} />}
          {paused ? '继续' : '暂停'}
        </button>
        <button
          type="button"
          onClick={() => setLogs([])}
          className="flex items-center gap-1 border border-night-500 px-2 py-0.5 text-xs text-text-secondary transition-colors duration-200 hover:text-text-primary"
        >
          <Trash size={11} />
          清屏
        </button>
      </div>

      <div className="min-h-0 flex-1 overflow-y-auto scroll-thin px-4 py-1">
        {visible.length === 0 ? (
          <p className="py-4 text-sm text-text-tertiary">
            {taskOnly && runId ? '当前任务还没有日志；切「全部」看进程全量。' : '等系统说第一句话。'}
          </p>
        ) : (
          visible.map((entry) => {
            const long = entry.message.length > 260 || entry.message.includes('\n')
            const open = expanded.has(entry.id)
            return (
              <div key={entry.id} className="border-b border-night-700 py-2 last:border-0">
                <div className="flex items-center gap-2 font-mono text-xs">
                  <span className="shrink-0 tabular-nums text-text-tertiary">{timeOf(entry.at)}</span>
                  <span className={cx('shrink-0 uppercase', logLevelTone(entry.level))}>{entry.level}</span>
                  <span className="truncate text-text-tertiary">{shortLogger(entry.logger)}</span>
                  {long ? (
                    <button
                      type="button"
                      onClick={() => toggle(entry.id)}
                      className="ml-auto flex shrink-0 items-center gap-0.5 text-text-secondary hover:text-text-primary"
                    >
                      {open ? <CaretUp size={11} /> : <CaretDown size={11} />}
                      {open ? '收起' : '展开'}
                    </button>
                  ) : null}
                </div>
                <p
                  className={cx(
                    'mt-1 whitespace-pre-wrap break-words font-mono text-xs leading-5 text-text-secondary',
                    !open && long && 'line-clamp-4',
                  )}
                >
                  {entry.message}
                </p>
              </div>
            )
          })
        )}
        <div ref={bottomRef} />
      </div>
    </section>
  )
}
