import { useEffect, useRef, useState } from 'react'
import { ArrowSquareOut, Export, Repeat } from '@phosphor-icons/react'
import type { ConsoleLoop, ConsoleView, FlowTopology } from '../lib/api'
import { channelLabel } from '../lib/console'
import { cx } from '../lib/cx'
import { runStatusLabel, runStatusTone } from '../lib/kernel'
import { Led } from '../components/Led'
import { FlowTable } from './FlowTable'
import { StepTable } from './StepTable'
import { TapeLoop } from './TapeLoop'
import { TopologyMap } from './TopologyMap'

const FALLBACK_PHASES = [
  { id: 'intake', label: '受理' },
  { id: 'plan', label: '计划' },
  { id: 'execute', label: '执行' },
  { id: 'verify', label: '验收' },
  { id: 'deliver', label: '交付' },
]

const TERMINAL = new Set(['completed', 'failed', 'cancelled'])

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

interface ConsoleScreenProps {
  view: ConsoleView | null
  topology: FlowTopology | null
  error: string | null
  /** 有 run 但视图还没回来：显示加载态，不要闪一屏"说一句目标"。 */
  loading: boolean
  onOpenConclusion: () => void
  onExport: () => void
  onRerun: (text: string) => void
  onGoEnvironments: () => void
  canExport: boolean
}

/**
 * 运行台：左环境（五相环），中栏（目标 → 步骤 → 事件流），右栏（部件拓扑）。
 * 终态后中栏自动切到结论；[过程] 可以切回去看步骤与流。
 */
export function ConsoleScreen({
  view,
  topology,
  error,
  loading,
  onOpenConclusion,
  onExport,
  onRerun,
  onGoEnvironments,
  canExport,
}: ConsoleScreenProps) {
  const [tab, setTab] = useState<'conclusion' | 'process'>('process')
  const [topologyOpen, setTopologyOpen] = useState(false)
  const previousTerminal = useRef(false)
  const terminal = view ? TERMINAL.has(view.terminal.status) : false
  const runKey = view?.run_id ?? ''

  // 换 run：回到过程态。终态到来：自动切结论态（只切一次，之后尊重用户选择）。
  useEffect(() => {
    setTab('process')
    setTopologyOpen(false)
    previousTerminal.current = false
  }, [runKey])

  useEffect(() => {
    if (terminal && !previousTerminal.current) setTab('conclusion')
    previousTerminal.current = terminal
  }, [terminal])

  const phases = topology?.phases ?? FALLBACK_PHASES
  const loop = view?.loop ?? emptyLoop(phases)
  const components = topology?.components ?? []

  return (
    <div className="flex min-h-0 flex-1">
      <aside className="hidden w-72 shrink-0 flex-col border-r border-night-500 lg:flex xl:w-80">
        <TapeLoop loop={loop} />
        <div className="min-h-0 flex-1 overflow-y-auto px-4 py-3 scroll-thin">
          <p className="rule-label mb-1.5">读法</p>
          <p className="text-xs leading-5 text-text-tertiary">
            一次输入 = 一圈。事件从「受理」出发，经过计划、执行、验收，最后在「交付」收口。
            每一步是一个循环，计数来自事件流，不是估算。
          </p>
        </div>
      </aside>

      <main className="flex min-h-0 min-w-0 flex-1 flex-col">
        <div className="flex shrink-0 items-baseline gap-3 border-b border-night-500 px-4 py-3">
          <span className="rule-label shrink-0">Goal</span>
          <p
            className={cx(
              'min-w-0 flex-1 truncate text-sm',
              view?.goal ? 'text-text-primary' : 'text-text-tertiary',
            )}
            title={view?.goal ?? undefined}
          >
            {view?.goal || '说一句目标，运行台会从受理开始记。'}
          </p>
          <div className="flex shrink-0 items-center gap-2">
            <button
              type="button"
              onClick={() => setTopologyOpen(true)}
              className="border border-night-500 px-2 py-0.5 text-xs text-text-secondary hover:text-text-primary xl:hidden"
            >
              拓扑
            </button>
            {terminal ? (
              <div className="flex border border-night-500">
                {(
                  [
                    ['conclusion', '结论'],
                    ['process', '过程'],
                  ] as const
                ).map(([key, label]) => (
                  <button
                    key={key}
                    type="button"
                    onClick={() => setTab(key)}
                    aria-pressed={tab === key}
                    className={cx(
                      'px-2 py-0.5 text-xs transition-colors duration-300 ease-base',
                      tab === key ? 'bg-night-700 text-text-primary' : 'text-text-secondary hover:text-text-primary',
                    )}
                  >
                    {label}
                  </button>
                ))}
              </div>
            ) : null}
          </div>
        </div>

        {error ? (
          <p className="shrink-0 border-b border-led-bad/40 bg-led-bad/10 px-4 py-2 text-xs text-led-bad">{error}</p>
        ) : null}

        {loading && !view ? (
          <div className="flex flex-1 items-center justify-center">
            <p className="font-mono text-xs text-text-tertiary">正在读取运行台…</p>
          </div>
        ) : !view || view.empty ? (
          <EmptyConsole onGoEnvironments={onGoEnvironments} />
        ) : terminal && tab === 'conclusion' ? (
          <TerminalSummary
            view={view}
            onOpenConclusion={onOpenConclusion}
            onExport={onExport}
            onRerun={onRerun}
            canExport={canExport}
          />
        ) : (
          <>
            <StepTable steps={view.steps} approvalLabels={view.approval_labels} status={view.loop.status} />
            <FlowTable rows={view.flow.rows} folded={view.flow.folded} components={components} />
          </>
        )}
      </main>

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

      {topologyOpen && topology ? (
        <div className="fixed inset-0 z-40 flex justify-end bg-black/60 xl:hidden" role="dialog" aria-modal="true">
          <div className="flex h-full w-[min(92vw,360px)] flex-col border-l border-night-500 bg-night-900">
            <div className="flex items-center justify-between border-b border-night-500 px-4 py-2">
              <span className="rule-label">部件拓扑</span>
              <button
                type="button"
                onClick={() => setTopologyOpen(false)}
                className="border border-night-500 px-2 py-0.5 text-xs text-text-secondary hover:text-text-primary"
              >
                关闭
              </button>
            </div>
            <TopologyMap
              topology={topology}
              activity={view?.activity ?? {}}
              unmapped={view?.unmapped_components ?? []}
            />
          </div>
        </div>
      ) : null}
    </div>
  )
}

function EmptyConsole({ onGoEnvironments }: { onGoEnvironments: () => void }) {
  return (
    <section
      aria-label="开始"
      className="flex min-h-0 flex-1 flex-col justify-center overflow-y-auto scroll-thin px-8 py-8"
    >
      <div className="w-full max-w-[820px]">
        <p className="rule-label">Standby</p>
        <h2 className="mt-2 text-xl text-text-primary">说一句目标，开始一圈</h2>
        <p className="mt-2 max-w-[600px] text-sm leading-6 text-text-secondary">
          一次输入就是一圈：事件从「受理」出发，经过计划、执行、验收，最后在「交付」收口。每一步用了什么工具、看到什么、谁判定的，都在这块屏上。
        </p>

        <ol className="mt-8 grid gap-px border border-night-500 bg-night-500 sm:grid-cols-3">
          {[
            ['01', '绑定被测环境', '目标地址与凭据存在服务端档案里，模型看不到。'],
            ['02', '说一句业务目标', '例如「跑一遍下单主链路」。planner 会把链路写进步骤表。'],
            ['03', '看结论并签发', '判不了的项标成待签发，归你拍板。'],
          ].map(([index, title, detail]) => (
            <li key={index} className="bg-night-900 p-4">
              <span className="font-mono text-xs tabular-nums text-text-tertiary">{index}</span>
              <p className="mt-1 text-sm text-text-primary">{title}</p>
              <p className="mt-1 text-xs leading-5 text-text-secondary">{detail}</p>
            </li>
          ))}
        </ol>

        <button
          type="button"
          onClick={onGoEnvironments}
          className="mt-4 border border-night-500 px-3 py-1.5 text-sm text-text-secondary transition-colors duration-300 ease-base hover:border-neon-cyan hover:text-text-primary"
        >
          先绑定被测环境
        </button>
      </div>
    </section>
  )
}

function TerminalSummary({
  view,
  onOpenConclusion,
  onExport,
  onRerun,
  canExport,
}: {
  view: ConsoleView
  onOpenConclusion: () => void
  onExport: () => void
  onRerun: (text: string) => void
  canExport: boolean
}) {
  const tone = runStatusTone(view.terminal.status)
  const contract = view.steps.filter((step) => step.verification === 'contract').length
  const executionOnly = view.steps.filter((step) => step.verification === 'execution_only').length
  const notRun = view.steps.filter((step) => step.verification === 'not_applicable').length

  return (
    <section aria-label="结论" className="flex min-h-0 flex-1 overflow-y-auto scroll-thin">
      <div className="mx-auto my-auto grid w-full max-w-[1140px] gap-8 px-6 py-6 xl:grid-cols-[minmax(0,1fr)_340px]">
        <div>
          <div className="flex items-center gap-2">
            <span className="rule-label">Conclusion</span>
            <Led tone={tone} size="sm" />
            <span className={cx('text-sm', tone === 'bad' ? 'text-led-bad' : 'text-text-primary')}>
              {runStatusLabel(view.terminal.status)}
            </span>
          </div>

          <p className="mt-4 text-base leading-7 text-text-primary">
            {view.terminal.summary || '这次运行没有给出摘要。'}
          </p>

          <dl className="mt-6 grid grid-cols-2 gap-px border border-night-500 bg-night-500 sm:grid-cols-4">
            {[
              ['事件', view.loop.events.toString()],
              ['已结算', `${view.loop.settled}/${view.loop.total}`],
              ['合同证据', contract.toString()],
              ['仅执行', executionOnly.toString()],
            ].map(([label, value]) => (
              <div key={label} className="bg-night-900 px-3 py-2">
                <dt className="text-xs text-text-tertiary">{label}</dt>
                <dd className="mt-0.5 font-mono text-sm tabular-nums text-text-primary">{value}</dd>
              </div>
            ))}
          </dl>

          {notRun > 0 ? (
            <p className="mt-3 text-xs text-text-tertiary">还有 {notRun} 步没有执行（覆盖说明里计入未执行）。</p>
          ) : null}

          <div className="mt-6 flex flex-wrap gap-2">
            <button
              type="button"
              onClick={onOpenConclusion}
              className="flex items-center gap-1.5 border border-night-500 px-3 py-2 text-sm text-text-primary transition-colors duration-300 ease-base hover:border-neon-cyan"
            >
              <ArrowSquareOut size={15} aria-hidden />
              看完整结论
            </button>
            <button
              type="button"
              onClick={onExport}
              disabled={!canExport}
              className={cx(
                'flex items-center gap-1.5 border px-3 py-2 text-sm transition-colors duration-300 ease-base',
                canExport
                  ? 'border-night-500 text-text-primary hover:border-neon-cyan'
                  : 'cursor-not-allowed border-night-500 text-text-tertiary',
              )}
            >
              <Export size={15} aria-hidden />
              导出
            </button>
            <button
              type="button"
              onClick={() =>
                onRerun('按刚才的场景再跑一遍，沿用已确认的标准逐条核对（只列差异，不判断原因）')
              }
              className="flex items-center gap-1.5 border border-night-500 px-3 py-2 text-sm text-text-secondary transition-colors duration-300 ease-base hover:text-text-primary"
            >
              <Repeat size={15} aria-hidden />
              再跑一遍
            </button>
          </div>

          <p className="mt-4 text-xs text-text-tertiary">
            结论的判定依据、待签发项与差异在「结论」页；这里只放执行事实。
          </p>
        </div>

        <aside className="border-t border-night-500 pt-4 xl:border-l xl:border-t-0 xl:pl-6 xl:pt-0">
          <p className="rule-label mb-2">判定依据（逐步）</p>
          <ul>
            {view.steps.map((step, index) => (
              <li
                key={step.id}
                className="flex items-baseline justify-between gap-2 border-b border-night-600 py-1.5 last:border-0"
              >
                <span className="flex min-w-0 items-baseline gap-2">
                  <span className="font-mono text-xs tabular-nums text-text-tertiary">
                    {channelLabel(index)}
                  </span>
                  <span className="truncate text-xs text-text-primary">{step.id}</span>
                </span>
                <span className="shrink-0 text-xs text-text-secondary">
                  {step.verification === 'contract'
                    ? '合同'
                    : step.verification === 'execution_only'
                      ? '仅执行'
                      : '—'}
                </span>
              </li>
            ))}
          </ul>
          <p className="mt-2 text-xs text-text-tertiary">命中 / 未命中 / 判不了，去「结论」页逐条看。</p>
        </aside>
      </div>
    </section>
  )
}
