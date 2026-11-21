import { useEffect, useMemo, useRef, useState } from 'react'
import { CaretDown } from '@phosphor-icons/react'
import { api, ApiError, type DeliveryView, type RunView, type ServerEvent } from '../lib/api'
import { buildStages, eventDetail, eventLabel, eventRowTone } from '../lib/kernel'
import { cx } from '../lib/cx'
import { Led } from './Led'

interface DataFlowPanelProps {
  runId: string | null
  /** Terminal runs get one last fetch, then the timer stops. */
  live: boolean
  run: RunView | null
  /** 当前对话的交付档位与原因（ChatReply.delivery）；历史 run 拿不到，只显示终态事实。 */
  delivery: DeliveryView | null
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
 * 段内单条过程事件：点击展开原始 payload。失败行红色——无论段是否展开，
 * 失败永远直接可见（链路视图的「哪里出了问题」不进抽屉）。
 */
function EventRow({
  event,
  open,
  onToggle,
}: {
  event: ServerEvent
  open: boolean
  onToggle: () => void
}) {
  const tone = eventRowTone(event.type, event.payload)
  const bad = tone === 'bad'
  const detail = eventDetail(event.type, event.payload)
  return (
    <div
      data-seq={event.seq}
      className={cx(
        'border-b border-night-600/40 last:border-0',
        bad && 'border-l-2 border-led-bad bg-led-bad/5',
      )}
    >
      <button
        type="button"
        onClick={onToggle}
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
    </div>
  )
}

/**
 * Left column: the run's chain told in five fixed stages — 受理/计划/执行/
 * 验收/交付，每段一句人话 + 一盏灯。失败行永远直接亮红；每段的过程事件
 * 收进二级展开（点段头），事件行再点开看原始 payload。
 */
export function DataFlowPanel({ runId, live, run, delivery }: DataFlowPanelProps) {
  const { events, error } = useEventStream(runId, live)
  const stages = useMemo(() => buildStages(events, run, delivery), [events, run, delivery])

  // 展开状态：单选段 + 单选 payload 行（技术细节默认收起）。
  const [openStage, setOpenStage] = useState<string | null>(null)
  const [openSeq, setOpenSeq] = useState<number | null>(null)
  useEffect(() => {
    setOpenStage(null)
    setOpenSeq(null)
  }, [runId])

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
            完整链路 · 五段
          </span>
          <span className="font-mono text-[10px] text-text-tertiary">{stateLabel}</span>
        </div>
        {!runId ? (
          <p className="flex flex-1 flex-col items-center justify-center px-3 py-5 text-center text-xs leading-relaxed text-text-tertiary">
            说一句话开始任务，
            <br />
            任务会按「受理 → 计划 → 执行 → 验收 → 交付」五段展示在这里。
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
            {stages.map((stage) => {
              const expanded = openStage === stage.id
              const expandable = stage.events.length > 0
              return (
                <section key={stage.id} className="border-b border-night-600/60 last:border-0">
                  <button
                    type="button"
                    onClick={() => {
                      if (expandable) setOpenStage(expanded ? null : stage.id)
                    }}
                    aria-expanded={expandable ? expanded : undefined}
                    title={expandable ? '展开这一段的过程事件' : undefined}
                    className={cx(
                      'flex w-full items-center gap-2 px-2 py-2 text-left transition-colors duration-300 ease-base',
                      expandable && 'hover:bg-night-600/40',
                    )}
                  >
                    <Led tone={stage.tone} size="sm" breathe={stage.tone === 'flow' && live} />
                    <span className="w-8 shrink-0 text-xs font-medium text-text-primary">
                      {stage.label}
                    </span>
                    <span
                      className={cx(
                        'min-w-0 flex-1 truncate text-[11px] leading-relaxed',
                        stage.tone === 'bad' ? 'text-led-bad' : 'text-text-secondary',
                      )}
                      title={stage.summary}
                    >
                      {stage.summary}
                    </span>
                    {expandable ? (
                      <span className="flex shrink-0 items-center gap-1 font-mono text-[9px] tabular-nums text-text-tertiary">
                        {stage.events.length}
                        <CaretDown
                          size={10}
                          aria-hidden
                          className={cx('transition-transform duration-300 ease-base', expanded && 'rotate-180')}
                        />
                      </span>
                    ) : (
                      <span className="shrink-0 font-mono text-[9px] tabular-nums text-text-tertiary">
                        {stage.at !== null ? timeOf(stage.at) : ''}
                      </span>
                    )}
                  </button>
                  {expanded
                    ? stage.events.map((event) => (
                        <EventRow
                          key={event.seq}
                          event={event}
                          open={openSeq === event.seq}
                          onToggle={() => setOpenSeq(openSeq === event.seq ? null : event.seq)}
                        />
                      ))
                    : stage.bad.map((event) => (
                        <EventRow
                          key={event.seq}
                          event={event}
                          open={openSeq === event.seq}
                          onToggle={() => setOpenSeq(openSeq === event.seq ? null : event.seq)}
                        />
                      ))}
                </section>
              )
            })}
          </div>
        )}
      </div>
    </aside>
  )
}
