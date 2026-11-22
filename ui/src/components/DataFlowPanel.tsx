import { useEffect, useMemo, useState } from 'react'

type Theme = 'dark' | 'light'
import { api, type TimelineItem, type TimelineView } from '../lib/api'
import type { RunView } from '../lib/api'
import { verificationLabel } from '../lib/kernel'
import { StarMap } from './StarMap'
import { ToolOutputCard } from './ToolOutputCard'

interface DataFlowPanelProps {
  runId: string | null
  live: boolean
  run: RunView | null
}

const STATUS_TEXT: Record<string, string> = {
  ok: 'text-neon-cyan',
  live: 'text-neon-magenta',
  bad: 'text-led-bad',
  warn: 'text-led-warn',
  skip: 'text-text-tertiary',
  pending: 'text-text-tertiary',
}

/**
 * Left column: the run as a constellation. One star per timeline node; click a
 * star to read that step. The boxed chain is gone on purpose — the star map is
 * the chain, laid out in the order things actually happened.
 */
export function DataFlowPanel({ runId, live, run }: DataFlowPanelProps) {
  const [timeline, setTimeline] = useState<TimelineView | null>(null)
  const [theme, setTheme] = useState<Theme>(() =>
    document.documentElement.dataset.theme === 'light' ? 'light' : 'dark',
  )
  const [selected, setSelected] = useState<number | null>(null)

  useEffect(() => {
    if (!runId) {
      setTimeline(null)
      setSelected(null)
      return
    }
    let cancelled = false
    let timer: number | undefined

    const tick = async () => {
      try {
        const data = await api.timeline(runId)
        if (!cancelled) setTimeline(data)
      } catch {
        // 读不到就让上一次的星图留着：闪断不该清空屏幕
      }
      if (!cancelled && live) timer = window.setTimeout(tick, 1200)
    }

    setSelected(null)
    void tick()
    return () => {
      cancelled = true
      if (timer !== undefined) window.clearTimeout(timer)
    }
  }, [runId, live])

  useEffect(() => {
    const observer = new MutationObserver(() => {
      setTheme(document.documentElement.dataset.theme === 'light' ? 'light' : 'dark')
    })
    observer.observe(document.documentElement, { attributes: true, attributeFilter: ['data-theme'] })
    return () => observer.disconnect()
  }, [])

  const nodes = useMemo(() => timeline?.nodes ?? [], [timeline])
  const picked: TimelineItem | null = selected !== null ? (nodes[selected] ?? null) : null

  return (
    <aside className="flex w-[30%] min-w-[18rem] shrink-0 flex-col overflow-hidden border-r border-night-600 bg-night-900/60">
      <div className="flex shrink-0 items-center justify-between border-b border-night-600 px-4 py-2">
        <span className="font-mono text-[10px] uppercase tracking-[0.22em] text-text-tertiary">
          {runId ? 'RUN CONSTELLATION' : 'STANDBY'}
        </span>
        <span className="font-mono text-[10px] tracking-[0.12em] text-text-tertiary">
          {run ? `${run.status} · 合同 ${run.verification?.contract ?? 0} · 仅执行 ${run.verification?.execution_only ?? 0}` : '—'}
        </span>
      </div>

      <div className="relative min-h-0 min-w-0 flex-1 overflow-hidden px-2 py-3">
        <StarMap
          nodes={nodes}
          live={live && nodes.length > 0}
          selected={selected}
          theme={theme}
          onSelect={(node) => setSelected(node.index ?? null)}
        />
      </div>

      <div className="shrink-0 border-t border-night-600 px-4 py-3">
        {picked ? (
          <div>
            <div className="flex items-baseline gap-2">
              <span className={`font-mono text-xs ${STATUS_TEXT[picked.status] ?? 'text-text-secondary'}`}>
                {picked.phase_label}
              </span>
              <span className="truncate text-sm text-text-primary">{picked.title}</span>
            </div>
            {picked.detail ? (
              <p className="mt-1.5 max-h-40 overflow-auto whitespace-pre-wrap break-words font-mono text-xs leading-relaxed text-text-secondary">
                {picked.detail}
              </p>
            ) : null}
            {picked.raw_outputs ? (
              <ToolOutputCard outputs={picked.raw_outputs} truncated={picked.raw_truncated} />
            ) : null}
            <p className="mt-1 font-mono text-[10px] text-text-tertiary">
              seq {picked.seq}
              {picked.verification ? ` · ${verificationLabel(picked.verification)}` : ''}
            </p>
          </div>
        ) : (
          <p className="font-mono text-xs text-text-tertiary">
            {runId ? '点一颗星看那一步的详情' : '说一句话，第一颗星会亮起来'}
          </p>
        )}
      </div>
    </aside>
  )
}
