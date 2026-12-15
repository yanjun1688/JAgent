import { useEffect, useMemo, useRef, useState } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import {
  MessageSquare,
  Plus,
  Search,
  Send,
  ShieldAlert,
  Sparkles,
  Square,
} from 'lucide-react'
import { toast } from 'sonner'
import { api, type ChatReply, type SessionSummary } from '@/lib/jagent'
import { formatTime } from '@/lib/format'
import { cn } from '@/lib/utils'
import { AppHeader } from '@/components/layout/app-header'
import { Main } from '@/components/layout/main'
import { MarkdownContent } from '@/components/markdown-content'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card'
import { Input } from '@/components/ui/input'
import { Textarea } from '@/components/ui/textarea'
import { RunTracker } from './run-tracker'

type UiMessage = {
  id: string
  role: 'you' | 'agent'
  text: string
  facts?: string
  at: number
}

const EXAMPLES = [
  '列出当前工作区文件并总结目录结构',
  '用 explore 排查目录中的线索并汇总发现',
  '用 code_runner 写 Python 脚本计算 [12, 25, 38, 45] 的均值与标准差',
]

function readSessionFromUrl(): string {
  const fromSearch = new URLSearchParams(window.location.search).get('session')
  if (fromSearch) return fromSearch
  const hashQuery = window.location.hash.split('?')[1] ?? ''
  return new URLSearchParams(hashQuery).get('session') ?? ''
}

function writeSessionToUrl(sid: string) {
  const url = new URL(window.location.href)
  if (sid) {
    url.searchParams.set('session', sid)
  } else {
    url.searchParams.delete('session')
  }
  window.history.replaceState(null, '', url.toString())
}

function describeApproval(what: string): { title: string; risk: string } {
  const lower = what.toLowerCase()
  if (lower.includes('code_runner')) {
    return { title: '沙箱代码执行', risk: '将在隔离沙箱中生成并运行 Python 脚本' }
  }
  if (lower.includes('fs.delete')) {
    return { title: '删除文件（不可逆）', risk: '将从工作区删除目标文件，无法撤销' }
  }
  if (lower.includes('shell.exec')) {
    return { title: '执行系统命令（不可逆）', risk: '将在沙箱中执行 Shell 命令' }
  }
  return { title: '高风险操作确认', risk: '该步骤需要人工确认后才会继续执行' }
}

export function ChatHome() {
  const queryClient = useQueryClient()
  const [sessionId, setSessionId] = useState(() => readSessionFromUrl())
  const [sessionFilter, setSessionFilter] = useState('')
  const [messages, setMessages] = useState<UiMessage[]>([])
  const [input, setInput] = useState('')
  const [busy, setBusy] = useState(false)
  const [cancelling, setCancelling] = useState(false)
  const [lastInput, setLastInput] = useState('')
  const [pending, setPending] = useState<ChatReply | null>(null)
  const [gate, setGate] = useState<{ runId: string; what: string } | null>(null)
  const [lastRunId, setLastRunId] = useState('')
  const bottomRef = useRef<HTMLDivElement>(null)
  const hydratedRef = useRef(false)

  useEffect(() => {
    bottomRef.current?.scrollIntoView({ block: 'end' })
  }, [messages.length, busy, pending, gate])

  const sessionsQuery = useQuery({
    queryKey: ['sessions'],
    queryFn: () => api.listSessions(),
    refetchInterval: 15000,
  })

  const sessionLastRun = useMemo(() => {
    if (!sessionId || !sessionsQuery.data) return ''
    return (
      sessionsQuery.data.sessions.find((s) => s.session_id === sessionId)
        ?.last_run_id ?? ''
    )
  }, [sessionId, sessionsQuery.data])

  const activeRunId = lastRunId || sessionLastRun

  const runQuery = useQuery({
    queryKey: ['chat-run', activeRunId],
    queryFn: () => api.getRun(activeRunId),
    enabled: Boolean(activeRunId),
    refetchInterval: (query) => {
      const st = query.state.data?.status
      return st === 'running' || st === 'waiting_human' || !st ? 2000 : false
    },
  })

  const consoleQuery = useQuery({
    queryKey: ['chat-console', activeRunId],
    queryFn: () => api.consoleView(activeRunId),
    enabled: Boolean(activeRunId),
    retry: false,
    refetchInterval: (query) => {
      const st = query.state.data?.loop.status
      return st === 'running' || st === 'waiting_human' || !st ? 2000 : false
    },
  })

  async function loadSessionMessages(sid: string) {
    try {
      const page = await api.sessionMessages(sid)
      setMessages(
        page.messages.map((m, idx) => ({
          id: `hist-${sid}-${m.seq}-${idx}`,
          role: m.role === 'user' ? 'you' : 'agent',
          text: m.text || (m.facts ? '本次只有事实块，模型没有给出解读。' : ''),
          facts: m.facts || undefined,
          at: m.at,
        }))
      )
    } catch (error) {
      toast.error(String(error))
    }
  }

  useEffect(() => {
    if (hydratedRef.current || !sessionId) return
    hydratedRef.current = true
    void loadSessionMessages(sessionId)
  }, [sessionId])

  function applyReply(reply: ChatReply) {
    const facts = reply.delivery?.facts?.trim()
    const text =
      reply.delivery?.interpretation?.trim() || reply.message?.trim() || ''
    if (facts || text) {
      setMessages((current) => [
        ...current,
        {
          id: `agent-${Date.now()}`,
          role: 'agent',
          text: text || '本次只有事实块，模型没有给出解读。',
          facts: facts || undefined,
          at: Date.now() / 1000,
        },
      ])
    }
    if (reply.run_id) setLastRunId(reply.run_id)
    if (reply.status === 'needs_input') setPending(reply)
    if (reply.approval && reply.run_id) {
      setGate({ runId: reply.run_id, what: reply.approval.what })
    } else {
      setGate(null)
    }
  }

  async function selectSession(session: SessionSummary) {
    if (busy) return
    hydratedRef.current = true
    setSessionId(session.session_id)
    writeSessionToUrl(session.session_id)
    setPending(null)
    setGate(null)
    setLastRunId(session.last_run_id ?? '')
    await loadSessionMessages(session.session_id)
  }

  async function send(
    raw: string,
    answers?: Record<string, string>,
    label?: string
  ) {
    const text = raw.trim()
    if (!text || busy) return
    setBusy(true)
    setPending(null)
    setMessages((current) => [
      ...current,
      {
        id: `you-${Date.now()}`,
        role: 'you',
        text: label ?? text,
        at: Date.now() / 1000,
      },
    ])
    setInput('')
    setLastInput(text)
    try {
      let sid = sessionId
      if (!sid) {
        const created = await api.createSession()
        sid = created.session_id
        hydratedRef.current = true
        setSessionId(sid)
        writeSessionToUrl(sid)
      }
      applyReply(await api.chat(text, answers, sid))
      void queryClient.invalidateQueries({ queryKey: ['sessions'] })
    } catch (error) {
      toast.error(String(error))
    } finally {
      setBusy(false)
    }
  }

  async function cancelActiveRun() {
    if (cancelling) return
    setCancelling(true)
    try {
      let targetId =
        runQuery.data?.status === 'running' ||
        runQuery.data?.status === 'waiting_human'
          ? activeRunId
          : ''
      if (!targetId) {
        const page = await api.listRuns(10)
        const running = page.runs.find(
          (r) => r.status === 'running' || r.status === 'waiting_human'
        )
        targetId = running?.run_id ?? activeRunId
      }
      if (!targetId) {
        toast.info('当前没有可停止的运行')
        return
      }
      await api.cancel(targetId, 'user cancelled from workbench')
      setLastRunId(targetId)
      toast.success('已发送停止请求')
    } catch (error) {
      toast.error(String(error))
    } finally {
      setCancelling(false)
    }
  }

  function decide(value: 'approve' | 'reject') {
    if (!gate) return
    setBusy(true)
    api
      .decide(gate.runId, value)
      .then((reply) => {
        setGate(null)
        applyReply(reply)
      })
      .catch((error) => toast.error(String(error)))
      .finally(() => setBusy(false))
  }

  function reset() {
    hydratedRef.current = false
    setSessionId('')
    writeSessionToUrl('')
    setMessages([])
    setPending(null)
    setGate(null)
    setLastRunId('')
    setInput('')
  }

  const filteredSessions = useMemo(() => {
    const all = sessionsQuery.data?.sessions ?? []
    const q = sessionFilter.trim().toLowerCase()
    if (!q) return all
    return all.filter(
      (s) =>
        s.title.toLowerCase().includes(q) ||
        s.session_id.toLowerCase().includes(q)
    )
  }, [sessionsQuery.data, sessionFilter])

  const isRunning = busy || runQuery.data?.status === 'running'
  const approvalMeta = gate ? describeApproval(gate.what) : null

  return (
    <>
      <AppHeader />
      <Main fixed className='flex min-h-0 flex-1 flex-col gap-3'>
        <div className='grid min-h-0 flex-1 gap-3 lg:grid-cols-[240px_minmax(0,1fr)_320px]'>
          {/* 左栏：会话列表 */}
          <Card className='hidden min-h-0 flex-col lg:flex'>
            <CardHeader className='shrink-0 flex-row items-center justify-between border-b py-3'>
              <CardTitle className='text-sm font-semibold'>会话</CardTitle>
              <Button
                variant='ghost'
                size='sm'
                onClick={reset}
                disabled={busy}
                className='h-7 px-2 text-xs'
              >
                <Plus className='size-3.5' />
                新对话
              </Button>
            </CardHeader>
            <div className='shrink-0 border-b p-2'>
              <div className='relative'>
                <Search className='absolute top-2 left-2 size-3.5 text-muted-foreground' />
                <Input
                  value={sessionFilter}
                  onChange={(e) => setSessionFilter(e.target.value)}
                  placeholder='搜索会话…'
                  className='h-7 pl-7 text-xs'
                />
              </div>
            </div>
            <CardContent className='min-h-0 flex-1 space-y-1 overflow-y-auto p-2'>
              {filteredSessions.length === 0 ? (
                <p className='px-2 py-6 text-center text-xs text-muted-foreground'>
                  {sessionFilter ? '没有匹配的会话' : '暂无历史会话'}
                </p>
              ) : (
                filteredSessions.map((s) => {
                  const active = s.session_id === sessionId
                  return (
                    <button
                      key={s.session_id}
                      type='button'
                      disabled={busy}
                      onClick={() => void selectSession(s)}
                      className={cn(
                        'flex w-full flex-col gap-1 rounded-md px-2.5 py-2 text-left transition-colors',
                        active
                          ? 'bg-accent text-accent-foreground'
                          : 'hover:bg-muted/60'
                      )}
                    >
                      <div className='flex items-center gap-1.5'>
                        <MessageSquare className='size-3.5 shrink-0 text-muted-foreground' />
                        <span className='truncate text-xs font-medium'>
                          {s.title || s.session_id}
                        </span>
                      </div>
                      <span className='text-[11px] text-muted-foreground'>
                        {formatTime(s.last_at)}
                      </span>
                    </button>
                  )
                })
              )}
            </CardContent>
          </Card>

          {/* 中栏：对话流 */}
          <Card className='flex min-h-0 flex-col'>
            <CardHeader className='shrink-0 flex-row items-center justify-between border-b py-3'>
              <div className='flex items-center gap-2'>
                <CardTitle className='text-base'>工作台</CardTitle>
                {sessionId ? (
                  <Badge variant='outline' className='font-mono text-[11px]'>
                    {sessionId}
                  </Badge>
                ) : null}
              </div>
              <Button
                variant='ghost'
                size='sm'
                onClick={reset}
                disabled={busy}
                className='lg:hidden'
              >
                <Plus className='size-4' />
                新对话
              </Button>
            </CardHeader>
            <CardContent className='flex min-h-0 flex-1 flex-col gap-3 pt-4'>
              <div className='min-h-0 flex-1 space-y-4 overflow-y-auto pe-1'>
                {messages.length === 0 ? (
                  <div className='space-y-3 py-8 text-center'>
                    <p className='text-sm font-medium'>
                      说一句话，规划工具、探索线索或运行沙箱代码
                    </p>
                    <div className='flex flex-col items-center gap-2'>
                      {EXAMPLES.map((example) => (
                        <Button
                          key={example}
                          variant='outline'
                          size='sm'
                          onClick={() => void send(example)}
                          disabled={busy}
                        >
                          <Sparkles className='size-4' />
                          {example}
                        </Button>
                      ))}
                    </div>
                  </div>
                ) : (
                  messages.map((message) => (
                    <div
                      key={message.id}
                      className={
                        message.role === 'you'
                          ? 'ms-auto max-w-[85%] rounded-lg border bg-muted px-3 py-2'
                          : 'me-auto max-w-[92%] space-y-2'
                      }
                    >
                      {message.role === 'you' ? (
                        <p className='text-sm leading-6 whitespace-pre-wrap'>
                          {message.text}
                        </p>
                      ) : (
                        <>
                          <MarkdownContent content={message.text} />
                          {message.facts ? (
                            <details className='rounded-md border bg-muted/30 px-2.5 py-1.5 text-xs'>
                              <summary className='cursor-pointer font-medium text-muted-foreground select-none hover:text-foreground'>
                                查看执行依据
                              </summary>
                              <pre className='mt-2 max-h-60 overflow-auto border-t pt-2 font-mono text-[11px] whitespace-pre-wrap'>
                                {message.facts}
                              </pre>
                            </details>
                          ) : null}
                        </>
                      )}
                    </div>
                  ))
                )}
                {busy ? (
                  <p className='text-sm text-muted-foreground'>
                    JAgent 执行中…
                  </p>
                ) : null}
                <div ref={bottomRef} />
              </div>

              {pending?.choices?.length ? (
                <div className='flex shrink-0 flex-wrap gap-2 border-t pt-3'>
                  {pending.choices.map((choice) => (
                    <Button
                      key={choice.value}
                      variant='outline'
                      size='sm'
                      onClick={() =>
                        void send(
                          lastInput,
                          { [pending?.slot ?? '']: choice.value },
                          choice.value
                        )
                      }
                      disabled={busy}
                    >
                      {choice.label}
                    </Button>
                  ))}
                </div>
              ) : null}

              {gate && approvalMeta ? (
                <div className='shrink-0 space-y-2 rounded-lg border border-amber-300 bg-amber-50/60 p-3 dark:border-amber-900 dark:bg-amber-950/30'>
                  <div className='flex items-center justify-between gap-2'>
                    <div className='flex items-center gap-1.5 text-sm font-semibold'>
                      <ShieldAlert className='size-4 text-amber-600 dark:text-amber-400' />
                      <span>{approvalMeta.title}</span>
                    </div>
                    <Badge variant='outline' className='text-[10px]'>
                      需确认
                    </Badge>
                  </div>
                  <p className='text-xs text-muted-foreground'>
                    {approvalMeta.risk}
                  </p>
                  <pre className='max-h-36 overflow-auto rounded-md border bg-background/80 p-2 font-mono text-xs whitespace-pre-wrap'>
                    {gate.what}
                  </pre>
                  <div className='flex gap-2'>
                    <Button
                      size='sm'
                      onClick={() => decide('approve')}
                      disabled={busy}
                    >
                      批准并继续
                    </Button>
                    <Button
                      variant='outline'
                      size='sm'
                      onClick={() => decide('reject')}
                      disabled={busy}
                    >
                      拒绝
                    </Button>
                  </div>
                </div>
              ) : null}

              <div className='flex shrink-0 items-end gap-2 border-t pt-3'>
                <Textarea
                  rows={2}
                  value={input}
                  placeholder='输入指令：探索线索、调用 MCP、运行沙箱计算…（Enter 发送，Shift+Enter 换行）'
                  onChange={(event) => setInput(event.target.value)}
                  onKeyDown={(event) => {
                    if (
                      event.key === 'Enter' &&
                      !event.shiftKey &&
                      !event.nativeEvent.isComposing
                    ) {
                      event.preventDefault()
                      void send(input)
                    }
                  }}
                />
                {isRunning ? (
                  <Button
                    variant='destructive'
                    onClick={() => void cancelActiveRun()}
                    disabled={cancelling}
                  >
                    <Square className='size-4' />
                    停止
                  </Button>
                ) : null}
                <Button
                  onClick={() => void send(input)}
                  disabled={busy || !input.trim()}
                >
                  <Send className='size-4' />
                  发送
                </Button>
              </div>
            </CardContent>
          </Card>

          <RunTracker
            runId={activeRunId}
            runData={runQuery.data}
            consoleData={consoleQuery.data}
          />
        </div>
      </Main>
    </>
  )
}
