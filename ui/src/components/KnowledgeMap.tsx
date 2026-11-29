import { useCallback, useEffect, useState } from 'react'
import { api, ApiError, type KnowledgePage } from '../lib/api'
import { cx } from '../lib/cx'

/**
 * 资产地图页（M8 前台 · 消费 M7 的 /api/knowledge）。
 *
 * PRD 回喂②的兑现：资产地图 = "检索视图（按环境聚合的观测档案）"——
 * 这里直接渲染知识书的索引页与章节（数据根 markdown，读端点即再物化）。
 * 已知边界如实显示：索引只覆盖已探测接口；真资产清单导入挂二阶段。
 */

function describeError(error: unknown): string {
  if (error instanceof ApiError) return error.detail
  return '出了点问题，请再试一次。'
}

export function KnowledgeMap() {
  const [page, setPage] = useState<KnowledgePage | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [chapter, setChapter] = useState<{ file: string; content: string } | null>(null)

  const reload = useCallback(async () => {
    setError(null)
    setChapter(null)
    try {
      const active = (await api.listEnvironments()).active
      if (!active) {
        setError('没有激活的被测环境：先到「被测环境」页创建并激活，探索之后地图会建立。')
        setPage(null)
        return
      }
      setPage(await api.knowledgePage(active))
    } catch (cause) {
      setError(describeError(cause))
      setPage(null)
    }
  }, [])

  useEffect(() => {
    void reload()
  }, [reload])

  const openChapter = async (envId: string, file: string) => {
    setError(null)
    try {
      setChapter(await api.knowledgeChapter(envId, file))
    } catch (cause) {
      setError(describeError(cause))
    }
  }

  return (
    <div className="mx-auto flex w-full max-w-[1100px] flex-col gap-4 px-4 py-4 sm:px-6">
      <header className="flex items-baseline gap-3">
        <h1 className="font-display text-lg font-bold tracking-wide text-text-primary">资产地图</h1>
        <span className="text-xs text-text-tertiary">
          当前被测环境已探测接口的档案（索引 + 章节，读时自动再物化）。"未探索区域"在导出的覆盖说明里如实披露。
        </span>
      </header>

      {error ? (
        <p className="border border-led-bad/50 bg-led-bad/10 px-3 py-2 text-sm text-led-bad">{error}</p>
      ) : null}

      {page ? (
        <div className="grid gap-4 lg:grid-cols-[320px_1fr]">
          <section className="border border-night-500 bg-night-800/50">
            <h2 className="border-b border-night-600 px-3 py-2 font-mono text-[11px] uppercase tracking-[0.14em] text-text-secondary">
              章节（{page.chapters.length}）
            </h2>
            <ul>
              {page.chapters.map((file) => (
                <li key={file} className="border-b border-night-600 last:border-0">
                  <button
                    type="button"
                    onClick={() => void openChapter(page.env_id, file)}
                    className={cx(
                      'w-full px-3 py-2 text-left font-mono text-xs transition-colors duration-300 ease-base',
                      chapter?.file === file ? 'bg-night-600 text-text-primary' : 'text-text-secondary hover:bg-night-600/60',
                    )}
                  >
                    {file}
                  </button>
                </li>
              ))}
            </ul>
          </section>
          <section className="border border-night-500 bg-night-800/50">
            <h2 className="border-b border-night-600 px-3 py-2 font-mono text-[11px] uppercase tracking-[0.14em] text-text-secondary">
              {chapter ? `章节 · ${chapter.file}` : `索引页 · ${page.env_id}`}
            </h2>
            <pre className="max-h-[60vh] overflow-y-auto scroll-thin whitespace-pre-wrap px-4 py-3 font-mono text-xs leading-5 text-text-secondary">
              {chapter ? chapter.content : page.index}
            </pre>
          </section>
        </div>
      ) : null}
    </div>
  )
}
