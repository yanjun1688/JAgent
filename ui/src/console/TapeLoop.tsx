import type { ConsoleLoop } from '../lib/api'
import { fmtDuration } from '../lib/console'
import { runStatusLabel, runStatusTone } from '../lib/kernel'
import { Led } from '../components/Led'
import { cx } from '../lib/cx'

const SIZE = 280
const CENTER = SIZE / 2
const RING = 90
const LABEL_R = 116

function polar(angle: number, radius: number): { x: number; y: number } {
  const radians = (angle * Math.PI) / 180
  return { x: CENTER + radius * Math.cos(radians), y: CENTER + radius * Math.sin(radians) }
}

function arcPath(startDeg: number, endDeg: number): string {
  const start = polar(startDeg, RING)
  const end = polar(endDeg, RING)
  return `M ${start.x.toFixed(2)} ${start.y.toFixed(2)} A ${RING} ${RING} 0 0 1 ${end.x.toFixed(2)} ${end.y.toFixed(2)}`
}

interface TapeLoopProps {
  loop: ConsoleLoop
}

/**
 * 五相环：受理 → 计划 → 执行 → 验收 → 交付。
 * 计数来自后端投影；活动相位只由"最后一条事件落在哪一相"决定。
 */
export function TapeLoop({ loop }: TapeLoopProps) {
  const activeIndex = Math.max(
    0,
    loop.phases.findIndex((phase) => phase.active),
  )
  const tone = runStatusTone(loop.status)

  return (
    <section aria-label="运行环" className="shrink-0 border-b border-night-500 px-4 pb-3 pt-4">
      <div className="mb-2 flex items-center justify-between">
        <span className="rule-label">Tape loop</span>
        <span className="flex items-center gap-1.5">
          <Led tone={tone} size="xs" breathe={loop.status === 'running'} />
          <span className={cx('font-mono text-xs', tone === 'bad' ? 'text-led-bad' : 'text-text-tertiary')}>
            {runStatusLabel(loop.status)}
          </span>
        </span>
      </div>

      <svg
        viewBox={`0 0 ${SIZE} ${SIZE}`}
        role="img"
        aria-label={`事件 ${loop.events} 条，已结算 ${loop.settled}/${loop.total} 步`}
        className="mx-auto block w-full max-w-[280px]"
      >
        <circle cx={CENTER} cy={CENTER} r={RING} fill="none" stroke="rgb(var(--night-600))" strokeWidth={1} />
        {loop.phases.map((phase, index) => {
          const angle = -90 + index * 72
          const active = phase.active
          return (
            <path
              key={phase.id}
              d={arcPath(angle - 30, angle + 30)}
              fill="none"
              stroke={active ? 'rgb(var(--neon-cyan))' : 'rgb(var(--night-500))'}
              strokeWidth={active ? 2 : 1}
              strokeLinecap="butt"
              className="arc-live"
              opacity={active ? 1 : 0.7}
            />
          )
        })}

        {loop.phases.map((phase, index) => {
          const angle = -90 + index * 72
          const point = polar(angle, RING)
          const label = polar(angle, LABEL_R)
          const active = phase.active
          return (
            <g key={`node-${phase.id}`}>
              <rect
                x={point.x - 3}
                y={point.y - 3}
                width={6}
                height={6}
                fill={active ? 'rgb(var(--neon-cyan))' : 'rgb(var(--night-500))'}
              />
              <text
                x={label.x}
                y={label.y - 2}
                textAnchor="middle"
                fontSize={12}
                fill={active ? 'rgb(var(--text-primary))' : 'rgb(var(--text-secondary))'}
              >
                {phase.label}
              </text>
              <text
                x={label.x}
                y={label.y + 13}
                textAnchor="middle"
                fontSize={12}
                fill={active ? 'rgb(var(--neon-cyan))' : 'rgb(var(--text-tertiary))'}
                fontFamily="Geist Mono, monospace"
              >
                {phase.count}
              </text>
            </g>
          )
        })}

        <text
          x={CENTER}
          y={CENTER - 14}
          textAnchor="middle"
          fontSize={12}
          fill="rgb(var(--text-tertiary))"
          letterSpacing={2}
        >
          EVENTS
        </text>
        <text
          x={CENTER}
          y={CENTER + 18}
          textAnchor="middle"
          fontSize={34}
          fill="rgb(var(--text-primary))"
          fontFamily="Geist Mono, monospace"
        >
          {loop.events.toString().padStart(3, '0')}
        </text>
        <text
          x={CENTER}
          y={CENTER + 40}
          textAnchor="middle"
          fontSize={12}
          fill="rgb(var(--text-tertiary))"
          fontFamily="Geist Mono, monospace"
          letterSpacing={1.5}
        >
          ROUND {loop.round.toString().padStart(2, '0')}
        </text>

        <circle
          key={`pulse-${loop.events}-${activeIndex}`}
          cx={polar(-90 + activeIndex * 72, RING).x}
          cy={polar(-90 + activeIndex * 72, RING).y}
          r={9}
          fill="none"
          stroke="rgb(var(--neon-cyan))"
          strokeWidth={1}
          className={loop.phases.some((phase) => phase.active) ? 'node-flash' : undefined}
          opacity={loop.phases.some((phase) => phase.active) ? 1 : 0}
        />
      </svg>

      <dl className="mt-3 grid grid-cols-2 gap-x-4 gap-y-1.5 border-t border-night-600 pt-3">
        {[
          ['事件', loop.events.toString()],
          ['终态', `${loop.settled}/${loop.total}`],
          ['债务', loop.debt.toString()],
          ['时长', fmtDuration(loop.duration_s)],
        ].map(([label, value]) => (
          <div key={label} className="flex items-baseline justify-between gap-2">
            <dt className="text-xs text-text-tertiary">{label}</dt>
            <dd
              className={cx(
                'font-mono text-xs tabular-nums',
                label === '债务' && loop.debt > 0 ? 'text-led-warn' : 'text-text-secondary',
              )}
            >
              {value}
            </dd>
          </div>
        ))}
      </dl>
    </section>
  )
}
