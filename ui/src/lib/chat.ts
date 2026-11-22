import type { Tone } from './kernel'

export interface ChatMessage {
  id: number
  role: 'you' | 'agent'
  text: string
  at: number
  /** A short label under the bubble, e.g. "已完成 · 2 步". */
  meta?: string
  tone?: Tone
  /** 输出分级徽标（"已核验" / "数字已核对" / "未核验·模型观点"）。 */
  badge?: string
  badgeTone?: Tone
  /** 本次实际跑过且通过的确定性检查（delivery.checks），由后端代码写。 */
  checks?: string[]
  /** 代码写的事实块（与 text 分开展示）。 */
  facts?: string
}
