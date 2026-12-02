import { useState } from 'react'
import { ShieldCheck, WarningCircle } from '@phosphor-icons/react'
import type { ApprovalView, Decision } from '../lib/api'
import { cx } from '../lib/cx'
import { Led } from './Led'

interface ApprovalGateProps {
  approval: ApprovalView
  busy: boolean
  onDecide: (decision: Decision, comment: string) => void
}

/**
 * 硬要求：批准前必须看见要执行的确切内容（approval.what），不看摘要、不看 hash。
 * 放在命令台上方，是唯一打断输入的地方。
 */
export function ApprovalGate({ approval, busy, onDecide }: ApprovalGateProps) {
  const [comment, setComment] = useState('')
  const readable = approval.what.trim() || approval.step_id || '（运行时没有提供可读说明）'

  return (
    <section aria-label="等待你确认" className="shrink-0 border-t border-led-human/40 bg-night-800">
      <div className="mx-auto flex w-full max-w-[1400px] flex-col gap-2 px-4 py-3">
        <div className="flex flex-wrap items-center gap-2">
          <Led tone="human" size="sm" breathe />
          <h2 className="text-sm font-medium text-text-primary">需要你确认</h2>
          <span className="font-mono text-xs uppercase tracking-[0.14em] text-led-human">approval gate</span>
          <span className="ml-auto font-mono text-xs text-text-tertiary">步骤 {approval.step_id || '—'}</span>
        </div>

        <p className="flex items-start gap-1.5 text-xs leading-5 text-text-secondary">
          <WarningCircle size={13} className="mt-0.5 shrink-0 text-led-warn" aria-hidden />
          这条操作会真的执行，而且不可撤销。先核对再决定。
        </p>

        <pre
          className={cx(
            'max-h-32 overflow-auto whitespace-pre-wrap break-words border border-night-500 bg-night-900 px-3 py-2',
            'font-mono text-xs leading-5 text-text-primary scroll-thin [overflow-wrap:anywhere]',
          )}
        >
          {readable}
        </pre>

        <div className="flex flex-wrap items-center gap-2">
          <label className="sr-only" htmlFor="approval-comment">
            备注
          </label>
          <input
            id="approval-comment"
            value={comment}
            onChange={(event) => setComment(event.target.value)}
            placeholder="备注（可选，会记进这次决定）"
            className={cx(
              'min-w-[180px] flex-1 border border-night-500 bg-night-900 px-2 py-1.5 text-sm text-text-primary',
              'placeholder:text-text-tertiary focus:border-neon-cyan focus:outline-none',
            )}
          />

          <button
            type="button"
            disabled={busy}
            onClick={() => onDecide('approve', comment.trim())}
            className={cx(
              'flex items-center gap-1.5 border px-3 py-1.5 text-sm font-semibold',
              'transition-colors duration-300 ease-base active:scale-[0.98]',
              busy
                ? 'cursor-not-allowed border-night-500 text-text-tertiary'
                : 'border-led-ok/70 text-led-ok hover:bg-led-ok/10',
            )}
          >
            <ShieldCheck size={15} weight="fill" aria-hidden />
            批准执行
          </button>

          <button
            type="button"
            disabled={busy}
            onClick={() => onDecide('reject', comment.trim())}
            className={cx(
              'border px-3 py-1.5 text-sm font-semibold transition-colors duration-300 ease-base',
              busy
                ? 'cursor-not-allowed border-night-500 text-text-tertiary'
                : 'border-led-bad/60 text-led-bad hover:bg-led-bad/10',
            )}
          >
            拒绝
          </button>
        </div>
      </div>
    </section>
  )
}
