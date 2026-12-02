import { useEffect, useMemo, useRef, useState } from 'react'
import type { FlowComponent, FlowRow } from '../lib/api'
import { fmtBytes, fmtClockMs, fmtDelta, toneOf } from '../lib/console'
import { cx } from '../lib/cx'

const TONE_DOT: Record<string, string> = {
  ok: 'bg-led-ok',
  warn: 'bg-led-warn',
  bad: 'bg-led-bad',
  live: 'bg-led-live',
  off: 'bg-led-off',
}

interface FlowTableProps {
  rows: FlowRow[]
  folded: number
  components: FlowComponent[]
}

/**
 * 事件流：一条事件一行。路由 = 后端投影给的两个部件；间隔 = 与上一条
 * 事件的时间差（不是工具延迟）。默认只显示关键事件，噪声可展开。
 */
export function FlowTable({ rows, folded, components }: FlowTableProps) {
  const [showAll, setShowAll] = useState(false)
  const [follow, setFollow] = useState(true)
  const scroller = useRef<HTMLDivElement>(null)

  const labels = useMemo(() => {
    const map = new Map<string, string>()
    for (const component of components) map.set(component.id, component.short)
    return map
  }, [components])

  const visible = useMemo(() => (showAll ? rows : rows.filter((row) => row.key)), [rows, showAll])

  useEffect(() => {
    const node = scroller.current
    if (!node || !follow) return
    node.scrollTop = node.scrollHeight
  }, [visible.length, follow])

  function onScroll() {
    const node = scroller.current
    if (!node) return
    const atBottom = node.scrollHeight - node.scrollTop - node.clientHeight < 24
    if (atBottom !== follow) setFollow(atBottom)
  }

  return (
    <section aria-label="事件流" className="flex min-h-0 flex-1 flex-col">
      <div className="flex shrink-0 items-center gap-3 px-4 pb-1.5 pt-3">
        <span className="rule-label">Data flow</span>
        <span className="font-mono text-xs tabular-nums text-text-tertiary">
          {visible.length}
          {!showAll && folded > 0 ? ` / +${folded} 折叠` : ''}
        </span>
        <div className="ml-auto flex items-center gap-1.5">
          <button
            type="button"
            onClick={() => setShowAll((value) => !value)}
            aria-pressed={showAll}
            className={cx(
              'border px-2 py-0.5 text-xs transition-colors duration-300 ease-base',
              showAll
                ? 'border-neon-cyan text-text-primary'
                : 'border-night-500 text-text-secondary hover:text-text-primary',
            )}
          >
            {showAll ? '全部事件' : '关键事件'}
          </button>
          <button
            type="button"
            onClick={() => setFollow((value) => !value)}
            aria-pressed={follow}
            className={cx(
              'border px-2 py-0.5 text-xs transition-colors duration-300 ease-base',
              follow
                ? 'border-neon-cyan text-text-primary'
                : 'border-night-500 text-text-secondary hover:text-text-primary',
            )}
          >
            {follow ? '跟随' : '已暂停'}
          </button>
        </div>
      </div>

      <div ref={scroller} onScroll={onScroll} className="min-h-0 flex-1 overflow-y-auto scroll-thin">
        {visible.length === 0 ? (
          <p className="px-4 py-6 text-sm text-text-tertiary">
            还没有事件。发一句话后，事件会从「受理」那一格开始流过部件。
          </p>
        ) : (
          <table className="w-full table-fixed border-collapse">
            <thead className="sticky top-0 z-10 bg-night-900">
              <tr className="border-y border-night-600 text-left">
                <th scope="col" className="w-12 px-4 py-1.5 font-normal">
                  <span className="rule-label">Seq</span>
                </th>
                <th scope="col" className="hidden w-28 px-2 py-1.5 font-normal sm:table-cell">
                  <span className="rule-label">Time</span>
                </th>
                <th scope="col" className="w-44 px-2 py-1.5 font-normal">
                  <span className="rule-label">Route</span>
                </th>
                <th scope="col" className="px-2 py-1.5 font-normal">
                  <span className="rule-label">Payload</span>
                </th>
                <th scope="col" className="hidden w-14 px-2 py-1.5 font-normal md:table-cell">
                  <span className="rule-label">Size</span>
                </th>
                <th scope="col" className="hidden w-16 px-2 py-1.5 font-normal md:table-cell">
                  <span className="rule-label">间隔</span>
                </th>
              </tr>
            </thead>
            <tbody>
              {visible.map((row) => {
                const tone = toneOf(row.tone)
                return (
                  <tr key={row.seq} className="row-in border-b border-night-600 last:border-0">
                    <td className="px-4 py-1.5">
                      <span className="flex items-center gap-1.5">
                        <span
                          aria-hidden
                          className={cx('inline-block h-1.5 w-1.5 rounded-full', TONE_DOT[tone])}
                        />
                        <span className="font-mono text-xs tabular-nums text-text-tertiary">
                          {row.seq.toString().padStart(3, '0')}
                        </span>
                      </span>
                    </td>
                    <td className="hidden px-2 py-1.5 sm:table-cell">
                      <span className="font-mono text-xs tabular-nums text-text-tertiary">
                        {fmtClockMs(row.at)}
                      </span>
                    </td>
                    <td className="px-2 py-1.5" title={row.verb}>
                      <span className="block truncate font-mono text-xs text-text-secondary">
                        {labels.get(row.src) ?? row.src} <span className="text-text-tertiary">→</span>{' '}
                        {labels.get(row.dst) ?? row.dst}
                      </span>
                    </td>
                    <td className="min-w-0 px-2 py-1.5">
                      <span className="block truncate text-xs text-text-primary" title={row.brief}>
                        {row.brief || '—'}
                      </span>
                    </td>
                    <td className="hidden px-2 py-1.5 md:table-cell">
                      <span className="font-mono text-xs tabular-nums text-text-tertiary">
                        {fmtBytes(row.bytes)}
                      </span>
                    </td>
                    <td className="hidden px-2 py-1.5 md:table-cell">
                      <span className="font-mono text-xs tabular-nums text-text-tertiary">
                        {fmtDelta(row.delta_ms)}
                      </span>
                    </td>
                  </tr>
                )
              })}
            </tbody>
          </table>
        )}
      </div>
    </section>
  )
}
