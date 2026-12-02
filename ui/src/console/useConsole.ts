import { useEffect, useState } from 'react'
import { api, ApiError, type ConsoleView } from '../lib/api'

const TERMINAL = new Set(['completed', 'failed', 'cancelled'])

export interface ConsoleState {
  view: ConsoleView | null
  error: string | null
}

/**
 * 运行台的唯一数据入口：一个端点、一次轮询、一个原子快照。
 * 终态读一次就停；App 仍持有 run/session 状态，这里不复制第二套。
 */
export function useConsole(runId: string | null, intervalMs = 900): ConsoleState {
  const [view, setView] = useState<ConsoleView | null>(null)
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    if (!runId) {
      setView(null)
      setError(null)
      return
    }
    let cancelled = false
    let timer: number | undefined

    const tick = async () => {
      try {
        const data = await api.consoleView(runId)
        if (cancelled) return
        setView(data)
        setError(null)
        if (!TERMINAL.has(data.terminal.status)) timer = window.setTimeout(tick, intervalMs)
      } catch (caught) {
        if (cancelled) return
        if (caught instanceof ApiError && caught.status === 404) {
          setView(null)
          setError(null)
          return
        }
        setError(caught instanceof ApiError ? caught.detail : '读取运行台失败。')
        timer = window.setTimeout(tick, 2000)
      }
    }

    setView(null)
    setError(null)
    void tick()
    return () => {
      cancelled = true
      if (timer !== undefined) window.clearTimeout(timer)
    }
  }, [runId, intervalMs])

  return { view, error }
}
