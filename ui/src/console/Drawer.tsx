import { useEffect, type ReactNode } from 'react'
import { X } from '@phosphor-icons/react'
import { cx } from '../lib/cx'

interface DrawerProps {
  title: string
  subtitle?: string
  onClose: () => void
  children: ReactNode
  wide?: boolean
}

/** 右侧抽屉：对话 / 日志。Esc 关闭，点遮罩关闭。 */
export function Drawer({ title, subtitle, onClose, children, wide = false }: DrawerProps) {
  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (event.key === 'Escape') onClose()
    }
    document.addEventListener('keydown', onKey)
    return () => document.removeEventListener('keydown', onKey)
  }, [onClose])

  return (
    <div className="fixed inset-0 z-50 flex justify-end bg-black/60" role="dialog" aria-modal="true" aria-label={title}>
      <button type="button" aria-label="关闭抽屉" className="flex-1 cursor-default" onClick={onClose} />
      <div
        className={cx(
          'animate-neon-in flex h-full flex-col border-l border-night-500 bg-night-900',
          wide ? 'w-[min(94vw,640px)]' : 'w-[min(94vw,440px)]',
        )}
      >
        <div className="flex shrink-0 items-center gap-2 border-b border-night-500 px-4 py-2">
          <h2 className="text-sm text-text-primary">{title}</h2>
          {subtitle ? <span className="font-mono text-xs text-text-tertiary">{subtitle}</span> : null}
          <button
            type="button"
            onClick={onClose}
            aria-label="关闭"
            className="ml-auto border border-night-500 p-1 text-text-tertiary transition-colors duration-300 ease-base hover:text-text-primary"
          >
            <X size={13} aria-hidden />
          </button>
        </div>
        <div className="flex min-h-0 flex-1 flex-col">{children}</div>
      </div>
    </div>
  )
}
