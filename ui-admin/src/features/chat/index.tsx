import { useEffect, useRef, useState } from 'react'
import { Link } from '@tanstack/react-router'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import {
  ArrowUpRight,
  MessageSquare,
  Plus,
  Send,
  Sparkles,
  Square,
} from 'lucide-react'
import { toast } from 'sonner'
import { api, type ChatReply, type SessionSummary } from '@/lib/jagent'
import { formatTime, statusLabel } from '@/lib/format'
import { cn } from '@/lib/utils'
import { AppHeader } from '@/components/layout/app-header'
import { Main } from '@/components/layout/main'
import { StatusBadge } from '@/components/status-badge'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card'
import { Textarea } from '@/components/ui/textarea'

/**
 * 首页 = 三栏智能体工作台：
 * 左栏（会话列表）+ 中栏（对话流 / 审批 / 停止）+ 右栏（实时阶段与步骤追踪）。
 */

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

export function ChatHome() {
  const queryClient = useQueryClient()
  const [sessionId, setSessionId] = useState('')
  const [messages, setMessages] = useState<UiMessage[]>([])
  const [input, setInput] = useState('')
  const [busy, setBusy] = useState(false)
  const [cancelling, setCancelling] = useState(false)
  const [lastInput, setLastInput] = useState('')
  const [pending, setPending] = useState<ChatReply | null>(null)
  const [gate, setGate] = useState<{ runId: string; what: string } | null>(null)
  const [lastRunId, setLastRunId] = useState('')
  const bottomRef = useRef<HTMLDivElement>(null)

  useEffect(() => {
    bottomRef.current?.scrollIntoView({ block: 'end' })
  }, [messages.length, busy, pending, gate])

  const sessionsQuery = useQuery({
    queryKey: ['sessions'],
    queryFn: () => api.listSessions(),
    refetchInterval: 15000,
  })

  const runQuery = useQuery({
    queryKey: ['chat-run', lastRunId],
    queryFn: () => api.getRun(lastRunId),
    enabled: Boolean(lastRunId),
    refetchInterval: (query) => {
      const st = query.state.data?.status
      return st === 'running' || st === 'waiting_human' || !st ? 2000 : false
    },
  })

  const consoleQuery = useQuery({
    queryKey: ['chat-console', lastRunId],
    queryFn: () => api.consoleView(lastRunId),
    enabled: Boolean(lastRunId),
    retry: false,
    refetchInterval: (query) => {
      const st = query.state.data?.loop.status
      return st === 'running' || st === 'waiting_human' || !st ? 2000 : false
    },
  })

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
    setSessionId(session.session_id)
    setPending(null)
    setGate(null)
    setLastRunId(session.last_run_id ?? '')
    try {
      const page = await api.sessionMessages(session.session_id)
      setMessages(
        page.messages.map((m, idx) => ({
          id: `hist-${session.session_id}-${m.seq}-${idx}`,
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
        setSessionId(sid)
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
          ? lastRunId
          : ''
      if (!targetId) {
        const page = await api.listRuns(10)
        const running = page.runs.find(
          (r) => r.status === 'running' || r.status === 'waiting_human'
        )
        targetId = running?.run_id ?? lastRunId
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
    setSessionId('')
    setMessages([])
    setPending(null)
    setGate(null)
    setLastRunId('')
    setInput('')
  }

  const sessions = sessionsQuery.data?.sessions ?? []
  const phases = consoleQuery.data?.loop.phases ?? []
  const consoleSteps = consoleQuery.data?.steps ?? []
  const steps = runQuery.data?.steps ?? []
  const isRunning = busy || runQuery.data?.status === 'running'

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
            <CardContent className='min-h-0 flex-1 space-y-1 overflow-y-auto p-2'>
              {sessions.length === 0 ? (
                <p className='px-2 py-6 text-center text-xs text-muted-foreground'>
                  暂无历史会话
                </p>
              ) : (
                sessions.map((s) => {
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
                          : 'me-auto max-w-[90%] space-y-2'
                      }
                    >
                      {message.facts ? (
                        <pre className='max-h-64 overflow-auto rounded-md border bg-muted/40 p-2 text-xs whitespace-pre-wrap'>
                          {message.facts}
                        </pre>
                      ) : null}
                      <p className='text-sm leading-6 whitespace-pre-wrap'>
                        {message.text}
                      </p>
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

              {gate ? (
                <div className='shrink-0 space-y-2 rounded-lg border border-amber-300 bg-amber-50/60 p-3 dark:border-amber-900 dark:bg-amber-950/30'>
                  <p className='text-sm font-medium'>这一步需要你确认</p>
                  <pre className='max-h-40 overflow-auto rounded-md bg-background/70 p-2 font-mono text-xs whitespace-pre-wrap'>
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
                  placeholder='输入指令：探索线索、调用 MCP、运行沙箱计算…（Ctrl+Enter 发送）'
                  onChange={(event) => setInput(event.target.value)}
                  onKeyDown={(event) => {
                    if (
                      event.key === 'Enter' &&
                      (event.metaKey || event.ctrlKey)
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

          {/* 右栏：实时执行追踪 */}
          <aside className='hidden min-h-0 overflow-y-auto lg:block'>
            <Card>
              <CardHeader className='border-b py-3'>
                <CardTitle className='text-sm font-semibold'>
                  执行追踪
                </CardTitle>
              </CardHeader>
              <CardContent className='space-y-4 pt-4 text-sm'>
                {!lastRunId ? (
                  <p className='text-xs text-muted-foreground'>
                    发送指令后，这里会实时展示 P → E → S 阶段状态与步骤清单。
                  </p>
                ) : (
                  <>
                    <div className='flex items-center justify-between gap-2'>
                      <span className='truncate font-mono text-xs text-muted-foreground'>
                        {lastRunId}
                      </span>
                      {runQuery.data ? (
                        <StatusBadge status={runQuery.data.status} />
                      ) : (
                        <Badge variant='outline'>
                          {statusLabel('running')}
                        </Badge>
                      )}
                    </div>

                    {phases.length > 0 ? (
                      <div className='space-y-1.5'>
                        <p className='text-xs font-medium text-muted-foreground'>
                          阶段进展
                        </p>
                        <div className='flex flex-wrap gap-1.5'>
                          {phases.map((p) => (
                            <Badge
                              key={p.id}
                              variant={
                                p.active
                                  ? 'default'
                                  : p.count > 0
                                    ? 'secondary'
                                    : 'outline'
                              }
                              className='text-[11px]'
                            >
                              {p.label}
                            </Badge>
                          ))}
                        </div>
                      </div>
                    ) : null}

                    {consoleSteps.length > 0 ? (
                      <div className='space-y-1.5'>
                        <p className='text-xs font-medium text-muted-foreground'>
                          执行步骤（{consoleSteps.length}）
                        </p>
                        <div className='space-y-1.5'>
                          {consoleSteps.map((step) => (
                            <div
                              key={step.id}
                              className='flex items-center justify-between gap-2 rounded-md border px-2.5 py-1.5 text-xs'
                            >
                              <div className='min-w-0'>
                                <p className='truncate font-mono font-medium'>
                                  {step.tool || step.id}
                                </p>
                                <p className='truncate font-mono text-[10px] text-muted-foreground'>
                                  {step.id}
                                </p>
                              </div>
                              <StatusBadge status={step.status} />
                            </div>
                          ))}
                        </div>
                      </div>
                    ) : steps.length > 0 ? (
                      <div className='space-y-1.5'>
                        <p className='text-xs font-medium text-muted-foreground'>
                          执行步骤（{steps.length}）
                        </p>
                        <div className='space-y-1.5'>
                          {steps.map((step) => (
                            <div
                              key={step.id}
                              className='flex items-center justify-between gap-2 rounded-md border px-2.5 py-1.5 text-xs'
                            >
                              <span className='truncate font-mono'>
                                {step.id}
                              </span>
                              <StatusBadge status={step.status} />
                            </div>
                          ))}
                        </div>
                      </div>
                    ) : null}

                    <div className='flex flex-wrap gap-2 pt-1'>
                      <Button size='sm' variant='outline' asChild>
                        <Link to='/runs/$runId' params={{ runId: lastRunId }}>
                          查看完整详情
                          <ArrowUpRight className='size-4' />
                        </Link>
                      </Button>
                      <Button size='sm' variant='ghost' asChild>
                        <Link to='/logs'>运行日志</Link>
                      </Button>
                    </div>
                  </>
                )}
              </CardContent>
            </Card>
          </aside>
        </div>
      </Main>
    </>
  )
}
