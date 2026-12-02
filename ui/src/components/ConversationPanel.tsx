import { useEffect, useRef, useState } from 'react'
import type { ChatReply } from '../lib/api'
import type { ChatMessage } from '../lib/chat'
import { cx } from '../lib/cx'
import { Led } from './Led'

interface ConversationPanelProps {
  messages: ChatMessage[]
  /** The open `needs_input` turn, if the runtime is waiting for an answer. */
  pending: ChatReply | null
  busy: boolean
  onChoice: (value: string) => void
}

function timeOf(at: number): string {
  const date = new Date(at)
  const pad = (value: number) => value.toString().padStart(2, '0')
  return `${pad(date.getHours())}:${pad(date.getMinutes())}`
}

/**
 * The conversation, not an intake form: the runtime's `message` is the voice,
 * and `choices` become neon buttons that answer the *previous* utterance.
 */

function FactsCard({ text }: { text: string }) {
  const [open, setOpen] = useState(false)
  const lines = text.split('\n')
  // 事实块可能是一行长 JSON（文件清单/响应体）：按字符数也判定"长"，
  // 折叠时用高度裁切，避免一整屏都是原始返回。
  const long = lines.length > 6 || text.length > 800
  const shown = open ? lines : lines.slice(0, 6)
  return (
    <div className="w-full max-w-[85%] border border-night-500 bg-black/60 px-3 py-2">
      <div className="mb-1 flex items-center justify-between font-mono text-xs uppercase tracking-[0.16em] text-text-tertiary">
        <span>事实（代码写）</span>
        {long ? (
          <button
            type="button"
            onClick={() => setOpen((value) => !value)}
            className="border border-night-500 px-1.5 py-0.5 text-text-secondary transition-colors duration-200 hover:bg-night-700"
          >
            {open ? '收起' : '展开事实'}
          </button>
        ) : null}
      </div>
      <pre
        className={cx(
          'whitespace-pre-wrap break-words font-mono text-xs leading-relaxed text-text-secondary [overflow-wrap:anywhere]',
          open ? 'max-h-96 overflow-auto scroll-thin' : 'max-h-28 overflow-hidden',
        )}
      >
        {shown.join('\n')}
      </pre>
    </div>
  )
}

export function ConversationPanel({ messages, pending, busy, onChoice }: ConversationPanelProps) {
  const endRef = useRef<HTMLDivElement>(null)

  useEffect(() => {
    endRef.current?.scrollIntoView({ block: 'end', behavior: 'smooth' })
  }, [messages.length, pending])

  const choices = pending?.choices ?? []

  return (
    <div className="flex min-h-0 flex-1 flex-col">
      <div className="min-h-0 flex-1 overflow-y-auto px-4 py-4 scroll-thin sm:px-6">
        <ol aria-live="polite" className="mx-auto flex w-full max-w-[760px] flex-col gap-5">
          {messages.map((message) => {
            const mine = message.role === 'you'
            return (
              <li
                key={message.id}
                className={cx('animate-row-in flex flex-col gap-1', mine ? 'items-end' : 'items-start')}
              >
                <div className="flex items-center gap-2">
                  {mine ? null : (
                    <Led
                      tone={message.tone ?? 'ok'}
                      size="xs"
                      breathe={message.tone === 'warn' || message.tone === 'human'}
                    />
                  )}
                  <span className="font-display text-xs uppercase tracking-[0.2em] text-text-tertiary">
                    {mine ? 'YOU' : 'JAGENT'}
                  </span>
                  <span className="font-mono text-xs tabular-nums text-text-tertiary">
                    {timeOf(message.at)}
                  </span>
                </div>
                {message.facts ? <FactsCard text={message.facts} /> : null}
                {message.facts && message.text ? (
                  <span className="font-mono text-xs uppercase tracking-[0.14em] text-led-warn">
                    模型解读（未校验）
                  </span>
                ) : null}
                {message.text ? (
                  <div
                    className={cx(
                      'max-w-[85%] whitespace-pre-wrap break-words px-3 py-2 text-base leading-7',
                      '[overflow-wrap:anywhere]',
                      mine
                        ? 'border border-neon-cyan/50 bg-neon-cyan/10 text-text-primary'
                        : 'panel-edge border border-night-500 bg-night-700 text-text-primary',
                    )}
                  >
                    {message.text}
                  </div>
                ) : null}
                {message.facts && message.text ? (
                  <p className="max-w-[85%] text-xs leading-relaxed text-text-tertiary">
                    模型解读未经语义校验，可能出错；请对照左栏“工具原始返回”自行核对。
                  </p>
                ) : null}
                {message.meta ? (
                  <span
                    className={cx(
                      'font-mono text-xs',
                      message.tone === 'bad'
                        ? 'text-led-bad'
                        : message.tone === 'warn'
                          ? 'text-led-warn'
                          : message.tone === 'human'
                            ? 'text-led-human'
                            : 'text-text-tertiary',
                    )}
                  >
                    {message.meta}
                  </span>
                ) : null}
              </li>
            )
          })}

          {busy ? (
            <li className="flex items-center gap-2">
              <Led tone="flow" size="xs" breathe />
              <span className="font-display text-xs uppercase tracking-[0.2em] text-text-tertiary">
                JAGENT 处理中
              </span>
              <span className="animate-caret font-mono text-sm text-neon-cyan">▊</span>
            </li>
          ) : null}

          {choices.length > 0 ? (
            <li className="animate-neon-in flex flex-col gap-2 border border-led-warn/50 bg-night-800 px-3 py-3 shadow-[0_0_18px_rgb(var(--led-warn)/0.08)]">
              <p className="font-mono text-xs uppercase tracking-[0.16em] text-led-warn">
                请选择一项 · {pending?.slot}
              </p>
              <div className="flex flex-wrap gap-2">
                {choices.map((choice) => (
                  <button
                    key={choice.value}
                    type="button"
                    disabled={busy}
                    onClick={() => onChoice(choice.value)}
                    className={cx(
                      'flex items-center gap-1.5 border px-3 py-1.5 text-sm',
                      'transition-all duration-300 ease-base',
                      busy
                        ? 'cursor-not-allowed border-night-500 text-text-tertiary'
                        : 'border-neon-amber/60 text-neon-amber hover:bg-neon-amber/10 hover:shadow-[0_0_14px_rgb(var(--neon-amber)/0.25)]',
                    )}
                  >
                    {choice.label}
                  </button>
                ))}
              </div>
            </li>
          ) : null}
          <div ref={endRef} />
        </ol>
      </div>
    </div>
  )
}
