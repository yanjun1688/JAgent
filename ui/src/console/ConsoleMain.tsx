import { ArrowSquareOut, Export, Repeat } from '@phosphor-icons/react'
import type { ConsoleView, FlowTopology } from '../lib/api'
import { cx } from '../lib/cx'
import { runStatusLabel, runStatusTone } from '../lib/kernel'
import { Led } from '../components/Led'
import { FlowTable } from './FlowTable'
import { StepTable } from './StepTable'

const TERMINAL = new Set(['completed', 'failed', 'cancelled'])

interface ConsoleMainProps {
  view: ConsoleView | null
  topology: FlowTopology | null
  loading: boolean
  error: string | null
  onOpenConclusion: () => void
  onExport: () => void
  onRerun: (text: string) => void
  onGoEnvironments: () => void
  canExport: boolean
}

/**
 * 过程详情（唯一入口：顶栏「过程详情」）：
 * GOAL → 结论条（终态才有）→ 步骤表 → 事件流，一屏从上往下读。
 *
 * 不再分「结论 / 过程」两个 tab：结论本来就该压在上面，过程紧跟着，
 * 中间不留一屏空白。
 */
export function ConsoleMain({
  view,
  topology,
  loading,
  error,
  onOpenConclusion,
  onExport,
  onRerun,
  onGoEnvironments,
  canExport,
}: ConsoleMainProps) {
  const terminal = view ? TERMINAL.has(view.terminal.status) : false

  return (
    <div className="flex min-h-0 flex-1 flex-col">
      <div className="flex shrink-0 items-baseline gap-3 border-b border-night-500 px-4 py-2">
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
        {terminal && view ? (
          <span className="flex shrink-0 items-center gap-1.5">
            <Led tone={runStatusTone(view.terminal.status)} size="xs" />
            <span className="text-xs text-text-secondary">{runStatusLabel(view.terminal.status)}</span>
          </span>
        ) : null}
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
      ) : (
        <>
          {terminal && view ? (
            <ConclusionStrip view={view} onOpenConclusion={onOpenConclusion} onExport={onExport} onRerun={onRerun} canExport={canExport} />
          ) : null}
          <StepTable steps={view.steps} approvalLabels={view.approval_labels} status={view.loop.status} />
          <FlowTable rows={view.flow.rows} folded={view.flow.folded} components={topology?.components ?? []} />
        </>
      )}
    </div>
  )
}

/** 终态结论条：总评 + 四个数 + 三个动作。不抢步骤表的位置。 */
function ConclusionStrip({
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
    <section aria-label="结论" className="shrink-0 border-b border-night-500 bg-night-800/40 px-4 py-3">
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
        <span className="rule-label">Conclusion</span>
        <Led tone={tone} size="sm" />
        <span className={cx('text-sm', tone === 'bad' ? 'text-led-bad' : 'text-text-primary')}>
          {runStatusLabel(view.terminal.status)}
        </span>
        <p className="min-w-0 flex-1 truncate text-sm text-text-secondary" title={view.terminal.summary}>
          {view.terminal.summary || '这次运行没有给出摘要。'}
        </p>
        <div className="flex shrink-0 gap-1.5">
          <button
            type="button"
            onClick={onOpenConclusion}
            className="flex items-center gap-1 border border-night-500 px-2 py-1 text-xs text-text-primary transition-colors duration-300 ease-base hover:border-neon-cyan"
          >
            <ArrowSquareOut size={13} aria-hidden />
            完整结论
          </button>
          <button
            type="button"
            onClick={onExport}
            disabled={!canExport}
            className={cx(
              'flex items-center gap-1 border px-2 py-1 text-xs transition-colors duration-300 ease-base',
              canExport
                ? 'border-night-500 text-text-primary hover:border-neon-cyan'
                : 'cursor-not-allowed border-night-500 text-text-tertiary',
            )}
          >
            <Export size={13} aria-hidden />
            导出
          </button>
          <button
            type="button"
            onClick={() => onRerun('按刚才的场景再跑一遍，沿用已确认的标准逐条核对（只列差异，不判断原因）')}
            className="flex items-center gap-1 border border-night-500 px-2 py-1 text-xs text-text-secondary transition-colors duration-300 ease-base hover:text-text-primary"
          >
            <Repeat size={13} aria-hidden />
            再跑一遍
          </button>
        </div>
      </div>

      <dl className="mt-2 grid grid-cols-2 gap-px border border-night-600 bg-night-600 sm:grid-cols-4">
        {[
          ['事件', view.loop.events.toString()],
          ['已结算', `${view.loop.settled}/${view.loop.total}`],
          ['合同证据', contract.toString()],
          ['仅执行', executionOnly.toString()],
        ].map(([label, value]) => (
          <div key={label} className="bg-night-900 px-3 py-1.5">
            <dt className="text-xs text-text-tertiary">{label}</dt>
            <dd className="mt-0.5 font-mono text-sm tabular-nums text-text-primary">{value}</dd>
          </div>
        ))}
      </dl>
      {notRun > 0 ? (
        <p className="mt-1.5 text-xs text-text-tertiary">还有 {notRun} 步没有执行（覆盖说明里计入未执行）。</p>
      ) : null}
    </section>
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
