import { useMemo, useState } from 'react'

/**
 * One generic card for every tool's raw output (D-062).
 *
 * No per-tool renderer: the backend hands us `step.finished.observations`
 * as name → text. We only truncate by default, expand on demand, and render
 * as plain text (React escapes it; never `dangerouslySetInnerHTML`).
 *
 * The raw return is NOT semantically verified. The caption says so; the model
 * interpretation lives elsewhere and is labelled "未校验" as well.
 */

export const RAW_OUTPUT_CAPTION =
  '以下为工具原始返回，未经过语义校验；请自行核对。模型解读仅供参考，可能出错。'

const PREVIEW_LINES = 6
const PREVIEW_CHARS = 2000

const SENSITIVE_KEY = /(api[_-]?key|access[_-]?key|token|secret|password|passwd|authorization|cookie)/i

function redact(name: string, value: string): string {
  return SENSITIVE_KEY.test(name) ? '（已隐藏敏感字段）' : value
}

function clip(text: string): { text: string; clipped: boolean } {
  const lines = text.split('\n')
  let clipped = false
  let visible = lines
  if (lines.length > PREVIEW_LINES) {
    visible = lines.slice(0, PREVIEW_LINES)
    clipped = true
  }
  let joined = visible.join('\n')
  if (joined.length > PREVIEW_CHARS) {
    joined = joined.slice(0, PREVIEW_CHARS)
    clipped = true
  }
  return { text: clipped ? `${joined}\n…（已截断，展开看更多）` : joined, clipped }
}

interface ToolOutputCardProps {
  outputs: Record<string, string>
  /** The backend already clipped a value; the full text is in the event/artifact. */
  truncated?: boolean
}

export function ToolOutputCard({ outputs, truncated = false }: ToolOutputCardProps) {
  const [open, setOpen] = useState(false)
  const entries = useMemo(
    () => Object.entries(outputs).filter(([, value]) => value !== ''),
    [outputs],
  )
  const full = useMemo(
    () => entries.map(([name, value]) => `${name}:\n${redact(name, value)}`).join('\n\n'),
    [entries],
  )
  const preview = useMemo(() => clip(full), [full])
  if (!entries.length) return null

  const body = open ? full : preview.text
  const canExpand = preview.clipped || truncated

  return (
    <div className="mt-2 border border-night-500 bg-black/50 px-3 py-2" aria-label="工具原始返回">
      <div className="mb-1 flex items-center justify-between gap-2">
        <span className="font-mono text-[10px] uppercase tracking-[0.16em] text-text-tertiary">
          工具原始返回（未校验）
        </span>
        {canExpand ? (
          <button
            type="button"
            onClick={() => setOpen((value) => !value)}
            className="border border-night-500 px-1.5 py-0.5 font-mono text-[10px] text-text-secondary transition-colors duration-200 hover:bg-night-700"
          >
            {open ? '收起' : '展开'}
          </button>
        ) : null}
      </div>
      <pre className="max-h-64 overflow-auto whitespace-pre-wrap break-words font-mono text-[11px] leading-relaxed text-text-secondary scroll-thin [overflow-wrap:anywhere]">
        {body}
      </pre>
      <p className="mt-1 text-[10px] leading-relaxed text-text-tertiary">
        {RAW_OUTPUT_CAPTION}
        {truncated ? ' 后端已截断单值；完整内容见事件/产物。' : ''}
      </p>
    </div>
  )
}
