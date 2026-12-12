import { useEffect, useMemo, useRef, useState } from 'react'
import { Pause, Play, RefreshCw, ScrollText, Trash2 } from 'lucide-react'
import { formatDateTime } from '@/lib/format'
import { api, type LogEntry } from '@/lib/jagent'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select'
import { EmptyState } from '@/components/empty-state'
import { AppHeader } from '@/components/layout/app-header'
import { Main } from '@/components/layout/main'
import { PageHeader } from '@/components/page-header'

const KEEP = 800

/** 按 id 合并并按 id 排序：历史轮询与 SSE 谁先到都不该互相覆盖。 */
function mergeLogs(current: LogEntry[], incoming: LogEntry[]): LogEntry[] {
  const byId = new Map<number, LogEntry>()
  for (const row of [...incoming, ...current]) byId.set(row.id, row)
  return [...byId.values()]
    .sort((left, right) => left.id - right.id)
    .slice(-KEEP)
}

export function Logs() {
  const [logs, setLogs] = useState<LogEntry[]>([])
  const [live, setLive] = useState(false)
  const [paused, setPaused] = useState(false)
  const [level, setLevel] = useState('all')
  const [search, setSearch] = useState('')
  const pausedRef = useRef(paused)
  useEffect(() => {
    pausedRef.current = paused
  }, [paused])
  const bottomRef = useRef<HTMLDivElement>(null)

  useEffect(() => {
    let cancelled = false
    api
      .pollLogs(-1)
      .then((page) => {
        if (cancelled) return
        // 不能整段替换：SSE 可能已经先送来了更早/更新的行。
        setLogs((current) => mergeLogs(current, page.logs))
      })
      .catch(() => {
        // 历史日志读不到不影响实时流；页面会显示空态。
      })

    const source = new EventSource(api.logStreamUrl())
    source.onopen = () => setLive(true)
    source.onerror = () => setLive(false)
    source.onmessage = (message) => {
      try {
        const entry = JSON.parse(message.data) as LogEntry
        setLive(true)
        if (pausedRef.current) return
        setLogs((current) =>
          current.some((row) => row.id === entry.id)
            ? current
            : [...current, entry].slice(-KEEP)
        )
      } catch {
        // 一行坏数据不打断整条流
      }
    }
    return () => {
      cancelled = true
      source.close()
    }
  }, [])

  async function loadLogs() {
    try {
      const page = await api.pollLogs(-1)
      setLogs((current) => mergeLogs(current, page.logs))
    } catch {
      // ignore; the stream is still the primary source
    }
  }

  useEffect(() => {
    if (!paused) bottomRef.current?.scrollIntoView({ block: 'end' })
  }, [logs, paused])

  const rows = useMemo(() => {
    const needle = search.trim().toLowerCase()
    return logs.filter((entry) => {
      if (level !== 'all' && entry.level !== level) return false
      if (!needle) return true
      return (
        entry.message.toLowerCase().includes(needle) ||
        entry.logger.toLowerCase().includes(needle)
      )
    })
  }, [logs, level, search])

  return (
    <>
      <AppHeader />
      <Main fluid className='flex min-h-0 flex-1 flex-col gap-4'>
        <PageHeader
          title='日志'
          description='进程日志（不是事件流）：用于排查模型调用、工具与传输问题。'
          actions={
            <div className='flex items-center gap-2'>
              <span className='flex items-center gap-1.5 text-xs text-muted-foreground'>
                <span
                  className={
                    live
                      ? 'size-2 rounded-full bg-emerald-500'
                      : 'size-2 rounded-full bg-muted-foreground/40'
                  }
                />
                {live ? '已连接' : '未连接'}
              </span>
              <Button
                variant='outline'
                size='sm'
                onClick={() => setPaused((value) => !value)}
              >
                {paused ? (
                  <Play className='size-4' />
                ) : (
                  <Pause className='size-4' />
                )}
                {paused ? '继续' : '暂停'}
              </Button>
              <Button variant='outline' size='sm' onClick={() => setLogs([])}>
                <Trash2 className='size-4' />
                清屏
              </Button>
              <Button
                variant='outline'
                size='sm'
                onClick={() => {
                  void loadLogs()
                }}
              >
                <RefreshCw className='size-4' />
                刷新
              </Button>
            </div>
          }
        />

        <div className='flex flex-wrap items-center gap-2'>
          <Select value={level} onValueChange={setLevel}>
            <SelectTrigger className='h-8 w-40'>
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              <SelectItem value='all'>全部级别</SelectItem>
              <SelectItem value='DEBUG'>DEBUG</SelectItem>
              <SelectItem value='INFO'>INFO</SelectItem>
              <SelectItem value='WARNING'>WARNING</SelectItem>
              <SelectItem value='ERROR'>ERROR</SelectItem>
            </SelectContent>
          </Select>
          <Input
            className='h-8 w-full max-w-sm'
            value={search}
            placeholder='搜索日志…'
            onChange={(event) => setSearch(event.target.value)}
          />
          <span className='text-xs text-muted-foreground'>
            {rows.length} 条
          </span>
        </div>

        <div className='min-h-0 flex-1 overflow-y-auto rounded-xl border bg-card'>
          {rows.length === 0 ? (
            <EmptyState
              title='还没有日志'
              description='运行一次任务，或等待进程输出。'
              icon={ScrollText}
              className='border-0'
            />
          ) : (
            <div className='divide-y font-mono text-xs'>
              {rows.map((entry) => (
                <div
                  key={entry.id}
                  className='flex flex-wrap gap-x-3 gap-y-1 px-3 py-2'
                >
                  <span className='w-40 shrink-0 pe-4 text-muted-foreground'>
                    {formatDateTime(entry.at)}
                  </span>
                  <span
                    className={
                      entry.level === 'ERROR'
                        ? 'w-16 shrink-0 text-destructive'
                        : entry.level === 'WARNING'
                          ? 'w-16 shrink-0 text-amber-600'
                          : 'w-16 shrink-0 text-muted-foreground'
                    }
                  >
                    {entry.level}
                  </span>
                  <span className='w-44 shrink-0 truncate pe-4 text-muted-foreground'>
                    {entry.logger}
                  </span>
                  <span className='min-w-0 flex-1 break-words whitespace-pre-wrap'>
                    {entry.message}
                  </span>
                </div>
              ))}
              <div ref={bottomRef} />
            </div>
          )}
        </div>
      </Main>
    </>
  )
}
