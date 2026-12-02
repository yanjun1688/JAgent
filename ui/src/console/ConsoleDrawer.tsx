import { useEffect, type ReactNode } from 'react'
import { X } from '@phosphor-icons/react'
import { runStatusLabel } from '../lib/kernel'

interface ConsoleDrawerProps {
  runId: string | null
  status: string | null
  onClose: () => void
  children: ReactNode
}

/**
 * 右侧过程详情抽屉：默认关闭，点顶栏「过程详情」或对话头的「过程详情 ↗」打开。
 * 对话始终是主视图；抽屉只是"看过程"的旁路，不抢输入与回复的位置。
 */
export function ConsoleDrawer({ runId, status, onClose, children }: ConsoleDrawerProps) {
  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (event.key === 'Escape') onClose()
    }
    document.addEventListener('keydown', onKey)
    return () => document.removeEventListener('keydown', onKey)
  }, [onClose])

  return (
    <div className="fixed inset-0 z-40 flex justify-end bg-black/60" role="dialog" aria-modal="true" aria-label="过程详情">
      <button type="button" aria-label="关闭过程详情" className="flex-1 cursor-default" onClick={onClose} />
      <div className="flex h-full w-[min(96vw,1400px)] flex-col border-l border-night-500 bg-night-900">
        <div className="flex shrink-0 items-center gap-3 border-b border-night-500 px-4 py-2">
          <span className="rule-label">过程详情</span>
          <span className="font-mono text-xs text-text-tertiary">{runId ?? '还没有任务'}</span>
          <span className="text-xs text-text-secondary">{runStatusLabel(status)}</span>
          <button
            type="button"
            onClick={onClose}
            aria-label="关闭"
            className="ml-auto border border-night-500 p-1 text-text-tertiary transition-colors duration-300 ease-base hover:text-text-primary"
          >
            <X size={13} aria-hidden />
          </button>
        </div>
        <div className="flex min-h-0 flex-1 flex-col overflow-hidden">{children}</div>
      </div>
    </div>
  )
}
