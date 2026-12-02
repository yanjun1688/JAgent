import type { ConsoleLoop, ConsoleView, FlowTopology } from '../lib/api'
import { TapeLoop } from './TapeLoop'
import { TopologyMap } from './TopologyMap'

const FALLBACK_PHASES = [
  { id: 'intake', label: '受理' },
  { id: 'plan', label: '计划' },
  { id: 'execute', label: '执行' },
  { id: 'verify', label: '验收' },
  { id: 'deliver', label: '交付' },
]

function emptyLoop(phases: { id: string; label: string }[]): ConsoleLoop {
  return {
    phases: phases.map((phase) => ({ ...phase, count: 0, active: false })),
    events: 0,
    round: 0,
    settled: 0,
    total: 0,
    debt: 0,
    duration_s: 0,
    status: '',
  }
}

/** 左栏：五相环 + 统计 + 读法。真相来自 console view；没有 run 时显示零态。 */
export function RunLoopRail({
  view,
  topology,
}: {
  view: ConsoleView | null
  topology: FlowTopology | null
}) {
  const loop = view?.loop ?? emptyLoop(topology?.phases ?? FALLBACK_PHASES)
  return (
    <aside className="hidden w-64 shrink-0 flex-col border-r border-night-500 lg:flex xl:w-72">
      <TapeLoop loop={loop} />
      <div className="min-h-0 flex-1 overflow-y-auto px-4 py-3 scroll-thin">
        <p className="rule-label mb-1.5">读法</p>
        <p className="text-xs leading-5 text-text-tertiary">
          一次输入 = 一圈。事件从「受理」出发，经过计划、执行、验收，最后在「交付」收口。每一步是一个循环，计数来自事件流，不是估算。
        </p>
      </div>
    </aside>
  )
}

/** 右栏：部件拓扑。事件走到哪亮哪。 */
export function RunTopologyRail({
  view,
  topology,
}: {
  view: ConsoleView | null
  topology: FlowTopology | null
}) {
  return (
    <aside className="hidden w-72 shrink-0 border-l border-night-500 xl:flex xl:w-80">
      {topology ? (
        <TopologyMap topology={topology} activity={view?.activity ?? {}} unmapped={view?.unmapped_components ?? []} />
      ) : (
        <div className="px-4 py-3">
          <p className="rule-label mb-2">Topology</p>
          <p className="text-xs text-text-tertiary">正在读取部件表…</p>
        </div>
      )}
    </aside>
  )
}
