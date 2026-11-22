import type { Tone } from './kernel'

export interface ChatMessage {
  id: number
  role: 'you' | 'agent'
  text: string
  at: number
  /** A short label under the bubble, e.g. "已完成 · 2 步". */
  meta?: string
  tone?: Tone
  /** 代码写的事实块（与 text 分开展示）。 */
  facts?: string
}
