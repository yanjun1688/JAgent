import { useMemo } from 'react'
import type { TimelineItem } from '../lib/api'

const PHASES = ['intake', 'plan', 'execute', 'verify', 'deliver'] as const

const PHASE_LABEL: Record<string, string> = {
  intake: '受理',
  plan: '计划',
  execute: '执行',
  verify: '验收',
  deliver: '交付',
}

const TONE: Record<string, { fill: string; glow: string; text: string }> = {
  ok: { fill: '#22D3EE', glow: 'url(#starGlow)', text: 'text-neon-cyan' },
  live: { fill: '#F0ABFC', glow: 'url(#starGlow)', text: 'text-neon-magenta' },
  bad: { fill: '#EF4444', glow: 'url(#starGlowBad)', text: 'text-led-bad' },
  warn: { fill: '#F59E0B', glow: 'url(#starGlow)', text: 'text-led-warn' },
  skip: { fill: '#4B5563', glow: '', text: 'text-text-tertiary' },
  pending: { fill: '#374151', glow: '', text: 'text-text-tertiary' },
}

const W = 760
const H = 250
const PAD = 48

interface StarMapProps {
  nodes: TimelineItem[]
  verdict: string
  live: boolean
  selected: number | null
  onSelect: (node: TimelineItem) => void
}

/**
 * The run as a constellation. One star per timeline node, lit in order; fast runs
 * light several at once, which is the flicker the operator asked for.
 */
export function StarMap({ nodes, verdict, live, selected, onSelect }: StarMapProps) {
  const points = useMemo(() => {
    const count = Math.max(nodes.length, 1)
    const span = W - PAD * 2
    return nodes.map((node, index) => {
      const x = PAD + (count === 1 ? span / 2 : (span * index) / (count - 1))
      const y = H / 2 + Math.sin(index * 1.15) * 62
      return { node, x, y }
    })
  }, [nodes])

  const bands = useMemo(() => {
    const seen = new Map<string, { start: number; end: number }>()
    points.forEach((point, index) => {
      const phase = point.node.phase
      const current = seen.get(phase)
      if (!current) seen.set(phase, { start: index, end: index })
      else current.end = index
    })
    return PHASES.filter((phase) => seen.has(phase)).map((phase) => {
      const range = seen.get(phase)!
      const from = points[range.start].x - 34
      const to = points[range.end].x + 34
      return { phase, from, to }
    })
  }, [points])

  if (nodes.length === 0) {
    return (
      <div className="flex h-full items-center justify-center px-6 text-center font-mono text-xs text-text-tertiary">
        星图会在任务开始时点亮第一颗星
      </div>
    )
  }

  const path = points.map((point) => `${point.x},${point.y}`).join(' ')

  return (
    <svg viewBox={`0 0 ${W} ${H}`} className="h-full w-full" role="img" aria-label="执行链路星图">
      <defs>
        <filter id="starGlow" x="-120%" y="-120%" width="340%" height="340%">
          <feGaussianBlur stdDeviation="4" result="blur" />
          <feMerge>
            <feMergeNode in="blur" />
            <feMergeNode in="SourceGraphic" />
          </feMerge>
        </filter>
        <filter id="starGlowBad" x="-120%" y="-120%" width="340%" height="340%">
          <feGaussianBlur stdDeviation="5" result="blur" />
          <feMerge>
            <feMergeNode in="blur" />
            <feMergeNode in="SourceGraphic" />
          </feMerge>
        </filter>
      </defs>

      {/* 五段分区：只做背景，不抢星图的视线 */}
      {bands.map((band) => (
        <g key={band.phase}>
          <rect
            x={band.from}
            y={18}
            width={Math.max(band.to - band.from, 56)}
            height={H - 36}
            rx={10}
            fill="#0B0B0B"
            stroke="#1F2937"
            strokeDasharray="2 6"
          />
          <text
            x={band.from + 8}
            y={32}
            className="fill-[#4B5563] font-mono"
            fontSize={10}
            letterSpacing="0.18em"
          >
            {PHASE_LABEL[band.phase] ?? band.phase}
          </text>
        </g>
      ))}

      <polyline
        points={path}
        fill="none"
        stroke="#164E63"
        strokeWidth={1.2}
        strokeDasharray="4 6"
        opacity={0.9}
      />

      {points.map((point, index) => {
        const tone = TONE[point.node.status] ?? TONE.pending
        const isSelected = selected === index
        return (
          <g
            key={`${point.node.seq}-${index}`}
            role="button"
            tabIndex={0}
            aria-label={`${point.node.phase_label} ${point.node.title}`}
            onClick={() => onSelect(point.node)}
            onKeyDown={(event) => {
              if (event.key === 'Enter' || event.key === ' ') onSelect(point.node)
            }}
            className="cursor-pointer outline-none"
          >
            {isSelected ? (
              <circle cx={point.x} cy={point.y} r={16} fill="none" stroke="#22D3EE" strokeWidth={1} opacity={0.7} />
            ) : null}
            <circle
              cx={point.x}
              cy={point.y}
              r={point.node.status === 'live' ? 8 : 6}
              fill={point.node.status === 'skip' ? 'none' : tone.fill}
              stroke={tone.fill}
              strokeWidth={point.node.status === 'skip' ? 1.4 : 0}
              filter={tone.glow || undefined}
              className={point.node.status === 'live' ? 'star-live' : undefined}
            />
            {index === points.length - 1 && verdict ? (
              <text x={point.x + 12} y={point.y - 12} className="fill-[#9CA3AF] font-mono" fontSize={10}>
                {verdict}
              </text>
            ) : null}
          </g>
        )
      })}

      {live && points.length > 0 ? (
        <circle
          cx={points[points.length - 1].x}
          cy={points[points.length - 1].y}
          r={14}
          fill="none"
          stroke="#F0ABFC"
          strokeWidth={1}
          className="star-live"
          opacity={0.6}
        />
      ) : null}
    </svg>
  )
}
