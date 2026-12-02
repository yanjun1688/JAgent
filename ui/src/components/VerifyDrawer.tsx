import { useEffect, useState } from 'react'
import { CheckCircle, Warning } from '@phosphor-icons/react'
import { api, ApiError, type VerifyView } from '../lib/api'
import { stepStatusLabel, stepStatusTone, verificationLabel } from '../lib/kernel'
import { cx } from '../lib/cx'
import { Drawer } from '../console/Drawer'
import { Led } from './Led'

interface VerifyDrawerProps {
  runId: string
  onClose: () => void
}

const VERDICT_LABEL: Record<string, string> = {
  completed: '声称已完成',
  failed: '声称失败',
  cancelled: '声称已取消',
  none: '没有终态',
}

/**
 * D-032：声称 vs 证据。只回答"模型说完成了，事件链支持吗"。
 *
 * 模型调用**不在这里**：它是成本/耗时观测，不是判定证据。放在这里只会
 * 让用户问"验证为什么会有模型调用"。要看调用去日志抽屉。
 */
export function VerifyDrawer({ runId, onClose }: VerifyDrawerProps) {
  const [view, setView] = useState<VerifyView | null>(null)
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    let cancelled = false
    api
      .verifyRun(runId)
      .then((data) => {
        if (!cancelled) setView(data)
      })
      .catch((caught) => {
        if (!cancelled) setError(caught instanceof ApiError ? caught.detail : '读取验证视图失败。')
      })
    return () => {
      cancelled = true
    }
  }, [runId])

  return (
    <Drawer title="验证对账" subtitle="声称 vs 证据 · D-032" onClose={onClose} wide>
      <div className="min-h-0 flex-1 overflow-y-auto scroll-thin px-4 py-4">
        {error ? (
          <p className="text-sm text-led-bad">{error}</p>
        ) : !view ? (
          <p className="text-sm text-text-tertiary">正在读取对账视图……</p>
        ) : (
          <div className="flex flex-col gap-4">
            <div className="border border-night-500 bg-night-800 px-3 py-3">
              <p className="flex items-center gap-2 text-sm text-text-primary">
                {view.consistent ? (
                  <CheckCircle
                    size={15}
                    className={view.claimed.verdict === 'failed' ? 'text-led-warn' : 'text-led-ok'}
                    aria-hidden
                  />
                ) : (
                  <Warning size={15} className="text-led-bad" aria-hidden />
                )}
                <span
                  className={
                    view.consistent
                      ? view.claimed.verdict === 'failed'
                        ? 'text-led-warn'
                        : 'text-led-ok'
                      : 'text-led-bad'
                  }
                >
                  {view.consistent
                    ? view.claimed.verdict === 'failed'
                      ? '失败，且原因可追溯'
                      : '声称与证据一致'
                    : '对账发现问题'}
                </span>
                <span className="ml-auto text-xs text-text-tertiary">
                  {VERDICT_LABEL[view.claimed.verdict] ?? view.claimed.verdict}
                </span>
              </p>
              {view.claimed.fail_reason ? (
                <p className="mt-1 font-mono text-xs text-text-secondary">原因：{view.claimed.fail_reason}</p>
              ) : null}
              {view.problems.length > 0 ? (
                <ul className="mt-2 flex flex-col gap-1 border-t border-night-600 pt-2">
                  {view.problems.map((problem) => (
                    <li key={problem} className="text-xs leading-relaxed text-led-bad">
                      · {problem}
                    </li>
                  ))}
                </ul>
              ) : null}
            </div>

            <div>
              <p className="mb-2 text-xs text-text-tertiary">步骤证据（{view.steps.length}）</p>
              <div className="flex flex-col gap-2">
                {view.steps.map((step) => {
                  const tone = stepStatusTone(step.status)
                  const observations = Object.keys(step.observations ?? {})
                  return (
                    <div key={step.step_id} className="border border-night-500 bg-night-800 px-3 py-2">
                      <div className="flex items-center gap-2">
                        <Led tone={tone} size="xs" />
                        <span className="min-w-0 flex-1 truncate text-sm text-text-primary">{step.step_id}</span>
                        <span className="font-mono text-xs text-text-tertiary">
                          {step.tool} · 尝试×{step.attempts}
                        </span>
                        <span className="text-xs text-text-secondary">{stepStatusLabel(step.status)}</span>
                      </div>

                      <div className="mt-1 flex flex-wrap items-center gap-x-3 gap-y-1 text-xs">
                        <span className={cx('font-mono', step.verified === 'pass' ? 'text-led-ok' : 'text-led-warn')}>
                          {verificationLabel(step.verification)}
                          {step.postcondition ? ` · ${step.postcondition}` : ''}
                        </span>
                        <span className="font-mono text-text-tertiary">检查 {step.checks.length} 条</span>
                        <span className="font-mono text-text-tertiary">观测 {observations.length} 项</span>
                        {step.invalidated ? <span className="font-mono text-led-warn">曾被失效</span> : null}
                        {step.error_code ? <span className="font-mono text-led-bad">{step.error_code}</span> : null}
                      </div>

                      <details className="mt-1.5">
                        <summary className="cursor-pointer text-xs text-text-tertiary hover:text-text-secondary">
                          工具参数
                        </summary>
                        <pre className="mt-1 max-h-32 overflow-auto whitespace-pre-wrap break-words border border-night-600 bg-night-900 px-2 py-1 font-mono text-xs leading-5 text-text-secondary scroll-thin [overflow-wrap:anywhere]">
                          {JSON.stringify(step.args, null, 2)}
                        </pre>
                      </details>

                      <details className="mt-1">
                        <summary className="cursor-pointer text-xs text-text-tertiary hover:text-text-secondary">
                          观测（{observations.length}）——判定就核对这些
                        </summary>
                        <pre className="mt-1 max-h-48 overflow-auto whitespace-pre-wrap break-words border border-night-600 bg-night-900 px-2 py-1 font-mono text-xs leading-5 text-text-secondary scroll-thin [overflow-wrap:anywhere]">
                          {observations.length > 0
                            ? JSON.stringify(step.observations, null, 2)
                            : '这一步没有留下观测。'}
                        </pre>
                      </details>
                    </div>
                  )
                })}
              </div>
            </div>

            <p className="border-t border-night-600 pt-3 text-xs leading-5 text-text-tertiary">
              本视图只核对「声称 vs 证据链」的一致性；合同证据表示工具合同后置条件为真，仅执行只表示工具执行成功。
              两者都不代表动作符合你的请求。模型调用属于成本/耗时观测，不是判定证据，请到日志抽屉查看。
            </p>
          </div>
        )}
      </div>
    </Drawer>
  )
}
