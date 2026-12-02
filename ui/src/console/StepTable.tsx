import type { ConsoleStep } from '../lib/api'
import { channelLabel } from '../lib/console'
import { runStatusLabel, stepStatusLabel, stepStatusTone, type Tone } from '../lib/kernel'
import { cx } from '../lib/cx'

const TONE_TEXT: Record<Tone, string> = {
  off: 'text-text-tertiary',
  ok: 'text-led-ok',
  warn: 'text-led-warn',
  bad: 'text-led-bad',
  flow: 'text-led-flow',
  human: 'text-led-human',
  live: 'text-led-live',
}

const VERIFICATION_SHORT: Record<string, string> = {
  contract: '合同',
  execution_only: '仅执行',
  not_applicable: '—',
}

interface StepTableProps {
  steps: ConsoleStep[]
  approvalLabels: Record<string, string>
  /** 计划在跑但步骤表还没到（投影有 run、没 plan 的极端态）。 */
  status: string
}

/**
 * 步骤表：一行一个计划步。名称只写"工具 + 主参数"——业务标题要等
 * planner 真的产出 title（二阶段），现在不替它编。
 */
export function StepTable({ steps, approvalLabels, status }: StepTableProps) {
  return (
    <section aria-label="步骤" className="flex max-h-[46%] shrink-0 flex-col border-b border-night-500">
      <div className="flex shrink-0 items-center justify-between px-4 pb-1.5 pt-3">
        <span className="rule-label">Steps</span>
        <span className="font-mono text-xs tabular-nums text-text-tertiary">
          {steps.length} 步{status ? ` · ${runStatusLabel(status)}` : ''}
        </span>
      </div>

      {steps.length === 0 ? (
        <p className="px-4 pb-4 text-sm text-text-tertiary">
          还没有计划。说一句目标，planner 会把链路写在这里。
        </p>
      ) : (
        <div className="min-h-0 flex-1 overflow-y-auto scroll-thin">
          <table className="w-full table-fixed border-collapse">
            <thead className="sticky top-0 z-10 bg-night-900">
              <tr className="border-y border-night-600 text-left">
              <th scope="col" className="w-16 px-4 py-1.5 font-normal">
                <span className="rule-label">步</span>
              </th>
              <th scope="col" className="px-2 py-1.5 font-normal">
                <span className="rule-label">工具 / 参数</span>
              </th>
              <th scope="col" className="w-16 px-2 py-1.5 font-normal">
                <span className="rule-label">进度</span>
              </th>
              <th scope="col" className="w-24 px-2 py-1.5 font-normal">
                <span className="rule-label">状态</span>
              </th>
              <th scope="col" className="hidden w-20 px-2 py-1.5 font-normal lg:table-cell">
                <span className="rule-label">验证</span>
              </th>
              <th scope="col" className="hidden w-20 px-2 py-1.5 font-normal xl:table-cell">
                <span className="rule-label">确认</span>
              </th>
            </tr>
          </thead>
          <tbody>
            {steps.map((step, index) => {
              const tone = stepStatusTone(step.status)
              const active = step.status === 'running'
              return (
                <tr
                  key={step.id}
                  className={cx(
                    'border-b border-night-600 last:border-0 transition-colors duration-300 ease-base',
                    active ? 'bg-night-800' : 'hover:bg-night-800/60',
                  )}
                >
                  <td className="px-4 py-2">
                    <span className="font-mono text-xs tabular-nums text-text-tertiary">
                      {channelLabel(index)}
                    </span>
                  </td>
                  <td className="min-w-0 px-2 py-2">
                    <div className="flex min-w-0 items-baseline gap-2">
                      <span className="truncate text-sm text-text-primary">{step.id}</span>
                      <span className="shrink-0 font-mono text-xs text-text-secondary">{step.tool}</span>
                    </div>
                    {step.arg ? (
                      <p className="mt-0.5 truncate font-mono text-xs text-text-tertiary">{step.arg}</p>
                    ) : null}
                  </td>
                  <td className="px-2 py-2">
                    <span
                      className="flex gap-0.5"
                      title={`派发 ${step.dispatched ? '是' : '否'} · 完成 ${step.finished ? '是' : '否'} · 判定 ${
                        step.verified ? '是' : '否'
                      }`}
                    >
                      {[step.dispatched, step.finished, step.verified].map((on, cell) => (
                        <span
                          key={cell}
                          className={cx('h-2 w-3', on ? 'bg-neon-cyan' : 'bg-night-600')}
                          aria-hidden
                        />
                      ))}
                    </span>
                    {step.attempts > 1 ? (
                      <span className="mt-0.5 block font-mono text-xs text-text-tertiary">×{step.attempts}</span>
                    ) : null}
                  </td>
                  <td className="px-2 py-2">
                    <span className={cx('flex items-center gap-1.5 text-xs', TONE_TEXT[tone])}>
                      <span className="inline-block h-1.5 w-1.5 rounded-full bg-current" aria-hidden />
                      {stepStatusLabel(step.status)}
                    </span>
                  </td>
                  <td className="hidden px-2 py-2 lg:table-cell">
                    <span className="text-xs text-text-secondary">
                      {VERIFICATION_SHORT[step.verification] ?? step.verification}
                    </span>
                  </td>
                  <td className="hidden px-2 py-2 xl:table-cell">
                    <span
                      className={cx(
                        'text-xs',
                        step.approval === 'pending'
                          ? 'text-led-warn'
                          : step.approval === 'rejected'
                            ? 'text-led-bad'
                            : 'text-text-secondary',
                      )}
                    >
                      {approvalLabels[step.approval] ?? step.approval}
                    </span>
                  </td>
                </tr>
              )
            })}
          </tbody>
          </table>
          {steps.length > 6 ? (
            <p className="sticky bottom-0 border-t border-night-600 bg-night-900 px-4 py-1 text-xs text-text-tertiary">
              共 {steps.length} 步 · 滚动查看
            </p>
          ) : null}
        </div>
      )}
    </section>
  )
}
