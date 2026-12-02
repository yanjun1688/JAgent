import { useEffect, useId, useRef, useState, type FormEvent, type KeyboardEvent } from 'react'
import { PaperPlaneRight } from '@phosphor-icons/react'
import type { Choice } from '../lib/api'
import { TONE_TEXT } from '../lib/console'
import type { Tone } from '../lib/kernel'
import { cx } from '../lib/cx'

interface CommandDeckProps {
  onSubmit: (text: string) => void
  busy: boolean
  /** 确认条打开时，下一步属于确认，不属于输入框。 */
  blocked?: boolean
  notice: string | null
  noticeTone: Tone
  chips: string[]
  choices: Choice[]
  onChoice: (value: string) => void
  /** 运行中显示取消入口；不造"暂停"这种运行时没有的动作。 */
  onCancel?: () => void
  /** 对话页：命令台收窄到和消息列同宽。 */
  compact?: boolean
}

/**
 * 命令台：状态行 + 追问选项 + 输入 + 快捷话术。
 * 一次输入 = 一个 turn；这里不解释结果，只负责把话送出去。
 */
export function CommandDeck({
  onSubmit,
  busy,
  blocked = false,
  notice,
  noticeTone,
  chips,
  choices,
  onChoice,
  onCancel,
  compact = false,
}: CommandDeckProps) {
  const [value, setValue] = useState('')
  const inputId = useId()
  const hintId = `${inputId}-hint`
  const area = useRef<HTMLTextAreaElement>(null)
  const canSend = value.trim().length > 0 && !busy && !blocked

  useEffect(() => {
    const node = area.current
    if (!node) return
    node.style.height = '0px'
    node.style.height = `${Math.min(node.scrollHeight, 120)}px`
  }, [value])

  function submit(event?: FormEvent) {
    event?.preventDefault()
    if (!canSend) return
    onSubmit(value)
    setValue('')
    area.current?.focus()
  }

  function onKeyDown(event: KeyboardEvent<HTMLTextAreaElement>) {
    if (event.key === 'Escape') {
      setValue('')
      return
    }
    if (event.key === 'Enter' && !event.shiftKey && !event.nativeEvent.isComposing) {
      event.preventDefault()
      submit()
    }
  }

  return (
    <footer className="shrink-0 border-t border-night-500 bg-night-900">
      <div
        className={cx(
          'mx-auto flex w-full flex-col gap-2 px-4 py-3',
          compact ? 'max-w-[1000px]' : 'max-w-[1400px]',
        )}
      >
        <p aria-live="polite" className={cx('min-h-5 text-sm', blocked ? TONE_TEXT.warn : notice ? TONE_TEXT[noticeTone] : 'text-text-tertiary')}>
          {blocked
            ? '先处理上面的确认：批准或拒绝之后，我们再继续。'
            : (notice ?? '面板只负责把过程显示出来，不替你决定。')}
        </p>

        {choices.length > 0 ? (
          <div className="flex flex-wrap gap-1.5" role="group" aria-label="选择下一步">
            {choices.map((choice) => (
              <button
                key={choice.value}
                type="button"
                disabled={busy}
                onClick={() => onChoice(choice.value)}
                className={cx(
                  'border px-2.5 py-1.5 text-left text-sm transition-colors duration-300 ease-base',
                  busy
                    ? 'cursor-not-allowed border-night-500 text-text-tertiary'
                    : 'border-night-500 text-text-primary hover:border-neon-cyan',
                )}
              >
                {choice.label}
              </button>
            ))}
          </div>
        ) : null}

        <form
          onSubmit={submit}
          className={cx(
            'flex items-end gap-2 border bg-night-800 px-3 py-2',
            'transition-colors duration-300 ease-base focus-within:border-neon-cyan',
            blocked ? 'border-night-500 opacity-60' : 'border-night-500',
          )}
        >
          <span aria-hidden className="pb-0.5 font-mono text-base leading-none text-neon-cyan">
            &gt;
          </span>
          <label htmlFor={inputId} className="sr-only">
            用自然语言描述你要测什么
          </label>
          <textarea
            id={inputId}
            ref={area}
            rows={1}
            value={value}
            onChange={(event) => setValue(event.target.value)}
            onKeyDown={onKeyDown}
            aria-describedby={hintId}
            autoComplete="off"
            autoFocus
            placeholder="说一句目标：要测哪个接口、看哪条链路"
            className="block w-full resize-none bg-transparent py-0.5 text-sm leading-6 text-text-primary placeholder:text-text-tertiary focus:outline-none"
          />
          <button
            type="submit"
            disabled={!canSend}
            className={cx(
              'flex shrink-0 items-center gap-1.5 border px-3 py-1.5 text-sm font-semibold leading-none',
              'transition-all duration-300 ease-base active:scale-[0.98]',
              canSend
                ? 'border-neon-cyan/70 text-neon-cyan hover:bg-neon-cyan/10'
                : 'cursor-not-allowed border-night-500 text-text-tertiary',
            )}
          >
            <PaperPlaneRight size={14} aria-hidden />
            发送
          </button>
        </form>

        <div className="flex flex-wrap items-center gap-2">
          <span className="text-xs text-text-tertiary">试试</span>
          {chips.map((chip) => (
            <button
              key={chip}
              type="button"
              onClick={() => {
                setValue(chip)
                area.current?.focus()
              }}
              className="max-w-64 truncate border border-night-500 px-2 py-0.5 text-xs text-text-secondary transition-colors duration-300 ease-base hover:text-text-primary"
            >
              {chip}
            </button>
          ))}
          {onCancel ? (
            <button
              type="button"
              onClick={onCancel}
              className="border border-led-bad/50 px-2 py-0.5 text-xs text-led-bad transition-colors duration-300 ease-base hover:bg-led-bad/10"
            >
              取消任务
            </button>
          ) : null}
          <span id={hintId} className="ml-auto hidden text-xs text-text-tertiary sm:inline">
            回车发送 · shift 回车换行
          </span>
        </div>
      </div>
    </footer>
  )
}
