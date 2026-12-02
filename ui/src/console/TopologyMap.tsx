import type { ConsoleActivity, FlowTopology } from '../lib/api'
import { toneOf } from '../lib/console'
import { cx } from '../lib/cx'
import { Led } from '../components/Led'

interface TopologyMapProps {
  topology: FlowTopology
  activity: Record<string, ConsoleActivity>
  unmapped: string[]
}

/**
 * 部件拓扑：左边一列事实（谁把事件交给谁），右边一组不变量。
 * 芯片只在事件真的触达时亮；没有映射的部件单独列出来，不假装没发生。
 */
export function TopologyMap({ topology, activity, unmapped }: TopologyMapProps) {
  return (
    <aside aria-label="部件拓扑" className="flex min-h-0 flex-1 flex-col">
      <div className="flex shrink-0 items-center justify-between border-b border-night-500 px-4 py-3">
        <span className="rule-label">Topology</span>
        <span className="font-mono text-xs text-text-tertiary">事件 → 部件</span>
      </div>

      <div className="min-h-0 flex-1 space-y-4 overflow-y-auto px-4 py-3 scroll-thin">
        {topology.groups.map((group) => {
          const items = topology.components.filter((component) => component.group === group.id)
          if (items.length === 0) return null
          return (
            <section key={group.id}>
              <h2 className="rule-label mb-1.5">{group.label}</h2>
              <ul className="flex flex-wrap gap-1.5">
                {items.map((component) => {
                  const hit = activity[component.id]
                  const tone = toneOf(hit?.tone)
                  return (
                    <li key={component.id}>
                      <span
                        className={cx(
                          'flex items-center gap-1.5 border px-1.5 py-1 text-xs',
                          component.layer === 'impl' && 'border-dashed',
                          component.layer === 'external' && 'border-night-600',
                          component.layer === 'core' && 'border-night-500',
                          hit ? 'text-text-primary' : 'text-text-secondary',
                        )}
                        title={hit ? `seq ${hit.seq} · ${hit.phase}` : '本次还没有事件经过'}
                      >
                        <Led tone={hit ? tone : 'off'} size="xs" flash={hit?.seq ?? 'idle'} />
                        <span className="whitespace-nowrap">{component.label}</span>
                      </span>
                    </li>
                  )
                })}
              </ul>
            </section>
          )
        })}

        {unmapped.length > 0 ? (
          <section>
            <h2 className="rule-label mb-1.5 text-led-bad">未映射</h2>
            <p className="font-mono text-xs text-led-bad">{unmapped.join(' · ')}</p>
          </section>
        ) : null}
      </div>

      <div className="shrink-0 border-t border-night-500 px-4 py-3">
        <h2 className="rule-label mb-1.5">不变量</h2>
        <ul className="space-y-1">
          {topology.invariants.map((item) => (
            <li key={item} className="flex gap-1.5 text-xs text-text-secondary">
              <span aria-hidden className="text-text-tertiary">
                ·
              </span>
              {item}
            </li>
          ))}
        </ul>
      </div>
    </aside>
  )
}
