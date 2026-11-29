import { useCallback, useEffect, useState } from 'react'
import { Download, X } from '@phosphor-icons/react'
import { api, ApiError, type RunExport } from '../lib/api'
import { cx } from '../lib/cx'

/**
 * 导出预览（M6/W4，PRD S7）：[复制] [下载]。
 * 文本由后端投影生成（已脱敏），前端不做任何再加工——所见即所得。
 */

type DocKind = 'one_pager' | 'evidence_package'

function describeError(error: unknown): string {
  if (error instanceof ApiError) return error.detail
  return '出了点问题，请再试一次。'
}

export function ExportModal({ runId, onClose }: { runId: string; onClose: () => void }) {
  const [bundle, setBundle] = useState<RunExport | null>(null)
  const [kind, setKind] = useState<DocKind>('one_pager')
  const [error, setError] = useState<string | null>(null)
  const [copied, setCopied] = useState(false)

  const load = useCallback(async () => {
    try {
      setBundle(await api.runExport(runId))
    } catch (cause) {
      setError(describeError(cause))
    }
  }, [runId])

  useEffect(() => {
    void load()
  }, [load])

  const text = bundle ? (kind === 'one_pager' ? bundle.one_pager : bundle.evidence_package) : ''

  const copy = async () => {
    try {
      await navigator.clipboard.writeText(text)
      setCopied(true)
      window.setTimeout(() => setCopied(false), 1500)
    } catch {
      setError('复制失败：请手动选择文本复制。')
    }
  }

  const download = () => {
    const blob = new Blob([text], { type: 'text/markdown;charset=utf-8' })
    const url = URL.createObjectURL(blob)
    const anchor = document.createElement('a')
    anchor.href = url
    anchor.download = `${runId}-${kind === 'one_pager' ? 'one-pager' : 'evidence-package'}.md`
    anchor.click()
    URL.revokeObjectURL(url)
  }

  return (
    <div className="absolute inset-0 z-40 flex items-center justify-center bg-night-900/80 px-4">
      <div className="flex max-h-[85vh] w-full max-w-[900px] flex-col border border-night-500 bg-night-800 shadow-2xl">
        <div className="flex items-center gap-2 border-b border-night-600 px-4 py-2">
          <span className="font-display text-sm font-bold text-text-primary">
            导出预览 · {runId}
          </span>
          <div className="ml-4 flex border border-night-500">
            {(
              [
                ['one_pager', '一页结论'],
                ['evidence_package', '证据包'],
              ] as const
            ).map(([key, label]) => (
              <button
                key={key}
                type="button"
                onClick={() => setKind(key)}
                className={cx(
                  'px-3 py-1 text-xs transition-colors duration-300 ease-base',
                  kind === key ? 'bg-night-600 text-text-primary' : 'text-text-secondary hover:text-text-primary',
                )}
              >
                {label}
              </button>
            ))}
          </div>
          <span className="ml-auto flex items-center gap-2">
            <button
              type="button"
              onClick={() => void copy()}
              disabled={!bundle}
              className="border border-neon-cyan/60 px-3 py-1 text-xs text-neon-cyan hover:bg-neon-cyan/10 disabled:opacity-60"
            >
              {copied ? '已复制' : '复制'}
            </button>
            <button
              type="button"
              onClick={download}
              disabled={!bundle}
              className="flex items-center gap-1 border border-neon-cyan/60 px-3 py-1 text-xs text-neon-cyan hover:bg-neon-cyan/10 disabled:opacity-60"
            >
              <Download size={12} aria-hidden />
              下载
            </button>
            <button
              type="button"
              onClick={onClose}
              aria-label="关闭导出预览"
              className="text-text-tertiary hover:text-text-primary"
            >
              <X size={16} aria-hidden />
            </button>
          </span>
        </div>
        <div className="min-h-0 flex-1 overflow-y-auto scroll-thin px-4 py-3">
          {error ? (
            <p className="text-sm text-led-bad">{error}</p>
          ) : bundle === null ? (
            <p className="text-sm text-text-tertiary">正在生成导出物……</p>
          ) : (
            <pre className="whitespace-pre-wrap font-mono text-xs leading-5 text-text-secondary">{text}</pre>
          )}
        </div>
        <div className="border-t border-night-600 px-4 py-2 text-[10px] text-text-tertiary">
          凭据与个人数据已按规则脱敏；机械规则外模式的残留由使用方评估后外发（PRD 铁律 10）。
        </div>
      </div>
    </div>
  )
}
