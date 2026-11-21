import { useEffect, useMemo, useRef, useState } from 'react'
import { api, ApiError, type RunView, type ServerEvent } from '../lib/api'
import { eventDetail, eventLabel, eventRowTone } from '../lib/kernel'
import { cx } from '../lib/cx'
import { Led } from './Led'

interface DataFlowPanelProps {
  runId: string | null
  /** Terminal runs get one last fetch, then the timer stops. */
  live: boolean
  run: RunView | null
}

const POLL_MS = 1000
/** 链路视图要「从头到尾」：合法 run 的事件数受预算上限约束，1000 条即全量。 */
const KEEP = 1000

function timeOf(at: number): string {
  const date = new Date(at * 1000)
  const pad = (value: number) => value.toString().padStart(2, '0')
  return `${pad(date.getHours())}:${pad(date.getMinutes())}:${pad(date.getSeconds())}`
}

/**
 * Incremental event poll driving the trace view. The timer is chained (not
 * `setInterval`) so two slow reads can never overlap; `next_seq` is the only
 * cursor this panel keeps.
 */
function useEventStream(runId: string | null, live: boolean) {
  const [events, setEvents] = useState<ServerEvent[]>([])
  const [error, setError] = useState<string | null>(null)
  const cursorRef = useRef(0)
  const runRef = useRef<string | null>(null)

  useEffect(() => {
    if (runRef.current !== runId) {
      runRef.current = runId
      cursorRef.current = 0
      setEvents([])
      setError(null)
    }
    if (!runId) return

    let cancelled = false
    let timer: number | undefined

    const tick = async () => {
      try {
        const page = await api.pollEvents(runId, cursorRef.current)
        if (cancelled) return
        cursorRef.current = page.next_seq
        setError(null)
        if (page.events.length > 0) {
          setEvents((current) => [...current, ...page.events].slice(-KEEP))
        }
      } catch (caught) {
        if (cancelled) return
        setError(caught instanceof ApiError ? caught.detail : '读取数据流失败，正在重试。')
      }
      if (!cancelled && live) {
        timer = window.setTimeout(tick, POLL_MS)
      }
    }

    void tick()

    return () => {
      cancelled = true
      if (timer !== undefined) window.clearTimeout(timer)
    }
  }, [runId, live])

  return { events, error }
}

/**
 * Left column: the full event chain of the selected run — nothing else.
 * Failures light up red and the view lands on them; every row opens its raw
 * payload for the details behind it.
 */
export function DataFlowPanel({ runId, live, run }: DataFlowPanelProps) {
  const { events, error } = useEventStream(runId, live)

  // 链路视图：展开哪一行（单行，payload 技术细节默认收起）。
  const [openSeq, setOpenSeq] = useState<number | null>(null)
  useEffect(() => setOpenSeq(null), [runId])

  const scrollRef = useRef<HTMLDivElement | null>(null)
  /** 用户停在底部时才跟随新事件；往上翻了就不抢滚动条。 */
  const pinnedRef = useRef(true)
  /** 「选中 run + run 状态」组合只做一次首屏定位，后续增量交给吸附。 */
  const locatedRef = useRef('')

  // 最后一条失败事件：失败的 run 打开链路时，视野直接带到「哪里出了问题」。
  const lastBadSeq = useMemo(() => {
    for (let index = events.length - 1; index >= 0; index -= 1) {
      const event = events[index]
      if (eventRowTone(event.type, event.payload) === 'bad') return event.seq
    }
    return null
  }, [events])

  // 首屏定位：失败 run 定到失败点并停住（不吸附）；其余定到末尾等待跟随。
  useEffect(() => {
    const key = `${runId ?? ''}|${run?.status ?? ''}`
    if (events.length === 0 || locatedRef.current === key) return
    locatedRef.current = key
    const container = scrollRef.current
    if (!container) return
    const row =
      run?.status === 'failed' && lastBadSeq !== null
        ? container.querySelector(`[data-seq="${lastBadSeq}"]`)
        : null
    if (row) {
      row.scrollIntoView({ block: 'center' })
      pinnedRef.current = false
    } else {
      container.scrollTop = container.scrollHeight
      pinnedRef.current = true
    }
  }, [events.length, runId, run?.status, lastBadSeq])

  // 实时跟随：仅当用户本来就停在底部。
  useEffect(() => {
    if (!live || !runId || events.length === 0) return
    if (locatedRef.current !== `${runId}|${run?.status ?? ''}`) return
    const container = scrollRef.current
    if (container && pinnedRef.current) container.scrollTop = container.scrollHeight
  }, [events.length, live, runId, run?.status])

  const stateLabel = runId ? `${events.length} 条 · ${live ? '实时' : '已结束'}` : '待机'

  return (
    <aside
      aria-label="完整链路"
      className="hidden min-h-0 w-[300px] shrink-0 flex-col border-r border-night-500 bg-night-800/60 px-4 py-4 xl:flex 2xl:w-[340px]"
    >
      <div className="flex min-h-0 flex-1 flex-col border border-night-600 bg-night-900/70">
        <div className="flex shrink-0 items-center justify-between border-b border-night-600 px-2 py-1.5">
          <span className="font-mono text-[10px] uppercase tracking-[0.16em] text-text-tertiary">
            完整链路
          </span>
          <span className="font-mono text-[10px] text-text-tertiary">{stateLabel}</span>
        </div>
        {!runId ? (
          <p className="flex flex-1 flex-col items-center justify-center px-3 py-5 text-center text-xs leading-relaxed text-text-tertiary">
            说一句话开始任务，
            <br />
            完整过程会在这里展示。
          </p>
        ) : events.length === 0 ? (
          <p className="flex flex-1 items-center justify-center px-3 py-5 text-center text-xs text-text-tertiary">
            {error ?? '任务刚开始，还没有事件'}
          </p>
        ) : (
          <div
            ref={scrollRef}
            onScroll={(e) => {
              const el = e.currentTarget
              pinnedRef.current = el.scrollHeight - el.scrollTop - el.clientHeight < 24
            }}
            className="min-h-0 flex-1 overflow-y-auto scroll-thin"
          >
            <ul className="flex flex-col">
              {events.map((event) => {
                const tone = eventRowTone(event.type, event.payload)
                const bad = tone === 'bad'
                const open = openSeq === event.seq
                const detail = eventDetail(event.type, event.payload)
                return (
                  <li
                    key={event.seq}
                    data-seq={event.seq}
                    className={cx(
                      'animate-neon-in border-b border-night-600/60 last:border-0',
                      bad && 'border-l-2 border-led-bad bg-led-bad/5',
                    )}
                  >
                    <button
                      type="button"
                      onClick={() => setOpenSeq(open ? null : event.seq)}
                      aria-expanded={open}
                      title="点开查看这一步的原始数据"
                      className={cx(
                        'flex w-full items-start gap-2 px-2 py-1.5 text-left transition-colors duration-300 ease-base hover:bg-night-600/40',
                        bad && 'px-2.5',
                      )}
                    >
                      <span className="mt-1.5 shrink-0">
                        <Led tone={tone} size="xs" flash={event.seq} />
                      </span>
                      <div className="flex min-w-0 flex-1 flex-col">
                        <span className={cx('text-xs', bad ? 'font-medium text-led-bad' : 'text-text-primary')}>
                          {eventLabel(event.type)}
                        </span>
                        {detail ? (
                          <span
                            className={cx(
                              'min-w-0 break-words font-mono text-[10px] leading-relaxed [overflow-wrap:anywhere]',
                              bad ? 'text-led-bad/80' : 'text-text-tertiary',
                            )}
                          >
                            {detail}
                          </span>
                        ) : null}
                      </div>
                      <span className="shrink-0 font-mono text-[9px] tabular-nums text-text-tertiary">
                        {timeOf(event.at)}
                      </span>
                    </button>
                    {open ? (
                      <pre className="mx-2 mb-2 max-h-48 overflow-auto whitespace-pre-wrap break-words border border-night-600 bg-night-900/80 px-2 py-1.5 font-mono text-[10px] leading-relaxed text-text-tertiary scroll-thin">
                        {JSON.stringify(event.payload, null, 2)}
                      </pre>
                    ) : null}
                  </li>
                )
              })}
            </ul>
          </div>
        )}
      </div>
    </aside>
  )
}
