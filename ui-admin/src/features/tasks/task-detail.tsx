import { useEffect, useMemo, useRef, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Link } from '@tanstack/react-router'
import { ArrowUpRight, Brain, MessageSquare, Send } from 'lucide-react'
import { toast } from 'sonner'
import { formatTime } from '@/lib/format'
import {
  api,
  friendlyErrorMessage,
  type ChatReply,
  type DeliveryDocumentView,
} from '@/lib/jagent'
import { useDeveloperMode } from '@/context/developer-mode-context'
import { Button } from '@/components/ui/button'
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from '@/components/ui/card'
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog'
import { Textarea } from '@/components/ui/textarea'
import { DeliveryDocuments } from '@/components/delivery-documents'
import { ErrorState } from '@/components/error-state'
import { AppHeader } from '@/components/layout/app-header'
import { Main } from '@/components/layout/main'
import { MarkdownContent } from '@/components/markdown-content'
import { PageHeader } from '@/components/page-header'

type UiMessage = {
  id: string
  role: 'you' | 'agent'
  text: string
  facts?: string
  documents?: DeliveryDocumentView[]
  at: number
}

export function TaskDetail({ sessionId }: { sessionId: string }) {
  const { devMode } = useDeveloperMode()
  const queryClient = useQueryClient()
  const [memoryOpen, setMemoryOpen] = useState(false)
  const history = useQuery({
    queryKey: ['messages', sessionId],
    queryFn: () => api.sessionMessages(sessionId),
  })
  const sessions = useQuery({
    queryKey: ['sessions'],
    queryFn: () => api.listSessions(),
    staleTime: 15_000,
  })
  // 记忆是收口阶段写的派生缓存；打开对话框才读，避免每次进任务页都打一次。
  const memory = useQuery({
    queryKey: ['memory', sessionId],
    queryFn: () => api.sessionMemory(sessionId),
    enabled: memoryOpen,
    retry: false,
  })

  const [optimistic, setOptimistic] = useState<
    Array<UiMessage & { baseCount: number }>
  >([])
  const [input, setInput] = useState('')
  const [busy, setBusy] = useState(false)
  const [pending, setPending] = useState<ChatReply | null>(null)
  const [lastInput, setLastInput] = useState('')
  const [runId, setRunId] = useState<string | null>(null)
  const [gate, setGate] = useState<{ runId: string; what: string } | null>(null)
  const bottomRef = useRef<HTMLDivElement>(null)

  const serverMessages = useMemo<UiMessage[]>(
    () =>
      (history.data?.messages ?? []).map((message) => ({
        id: `${message.seq}`,
        role: message.role === 'user' ? 'you' : 'agent',
        text: message.text,
        facts: message.facts || undefined,
        documents: message.documents?.length ? message.documents : undefined,
        at: message.at,
      })),
    [history.data]
  )

  const messages = useMemo<UiMessage[]>(() => {
    const extra = optimistic.filter((m) => m.baseCount >= serverMessages.length)
    return [...serverMessages, ...extra]
  }, [serverMessages, optimistic])

  useEffect(() => {
    bottomRef.current?.scrollIntoView({ block: 'end' })
  }, [messages.length, busy, pending, gate])

  const session = sessions.data?.sessions.find(
    (row) => row.session_id === sessionId
  )
  // 还没发过消息时接上会话最近一次运行；派生即可，不写回 state（少一轮渲染）。
  const shownRunId = runId ?? session?.last_run_id ?? null

  const decision = useMutation({
    mutationFn: (value: 'approve' | 'reject') =>
      api.decide(gate?.runId ?? '', value),
    onSuccess: (reply) => {
      setGate(null)
      applyReply(reply)
    },
    onError: (error) => toast.error(friendlyErrorMessage(error)),
  })

  async function send(
    text: string,
    answers?: Record<string, string>,
    label?: string
  ) {
    const trimmed = text.trim()
    if (!trimmed || busy) return
    setBusy(true)
    setPending(null)
    setGate(null)
    const baseCount = serverMessages.length
    setOptimistic((current) => [
      ...current,
      {
        id: `local-${Date.now()}`,
        role: 'you',
        text: label ?? trimmed,
        at: Date.now() / 1000,
        baseCount,
      },
    ])
    setInput('')
    setLastInput(trimmed)
    try {
      const reply = await api.chat(trimmed, answers, sessionId)
      if (reply.run_id) setRunId(reply.run_id)
      applyReply(reply)
    } catch (error) {
      toast.error(friendlyErrorMessage(error))
    } finally {
      setBusy(false)
    }
  }

  function applyReply(reply: ChatReply) {
    const facts = reply.delivery?.facts?.trim()
    const text =
      reply.delivery?.interpretation?.trim() || reply.message?.trim() || ''
    const documents = reply.delivery?.documents
    if (facts || text || documents?.length) {
      const baseCount = serverMessages.length
      setOptimistic((current) => [
        ...current,
        {
          id: `agent-${Date.now()}`,
          role: 'agent',
          text: text || '本次只有事实块，模型没有给出解读。',
          facts: facts || undefined,
          documents: documents?.length ? documents : undefined,
          at: Date.now() / 1000,
          baseCount,
        },
      ])
    }
    if (reply.run_id) setRunId(reply.run_id)
    if (reply.status === 'needs_input') setPending(reply)
    if (reply.approval && reply.run_id) {
      setGate({ runId: reply.run_id, what: reply.approval.what })
    } else {
      setGate(null)
    }
    // 收口可能刚写过记忆，让下一次打开对话框读新的。
    void queryClient.invalidateQueries({ queryKey: ['messages', sessionId] })
    void queryClient.invalidateQueries({ queryKey: ['sessions'] })
    void queryClient.invalidateQueries({ queryKey: ['memory', sessionId] })
  }

  function choose(value: string) {
    if (!pending?.slot || !lastInput) return
    void send(lastInput, { [pending.slot]: value }, value)
  }

  return (
    <>
      <AppHeader />
      <Main fixed className='flex min-h-0 flex-1 flex-col gap-4'>
        <div className='shrink-0 space-y-4'>
          <Button variant='ghost' size='sm' className='w-fit' asChild>
            <Link to='/tasks'>任务</Link>
          </Button>

          <PageHeader
            title={session?.title || '任务'}
            description={
              devMode
                ? `${sessionId}${session ? ` · ${session.turns} 轮 / ${session.runs} 次运行` : ''}`
                : session
                  ? `${session.turns} 轮 / ${session.runs} 次运行`
                  : '任务对话与执行记录'
            }
            actions={
              <div className='flex gap-2'>
                <Button
                  variant='outline'
                  size='sm'
                  onClick={() => setMemoryOpen(true)}
                >
                  <Brain className='size-4' />
                  记忆
                </Button>
                {shownRunId ? (
                  <Button variant='outline' size='sm' asChild>
                    <Link to='/runs/$runId' params={{ runId: shownRunId }}>
                      最近运行
                      <ArrowUpRight className='size-4' />
                    </Link>
                  </Button>
                ) : null}
              </div>
            }
          />
        </div>

        <Card className='flex min-h-0 flex-1 flex-col'>
          <CardHeader className='shrink-0 border-b py-3'>
            <CardTitle className='flex items-center gap-2 text-base'>
              <MessageSquare className='size-4' />
              对话
            </CardTitle>
            <CardDescription>
              历史消息来自事件流；发送后直接接在新的运行上。
            </CardDescription>
          </CardHeader>
          <CardContent className='flex min-h-0 flex-1 flex-col gap-3 pt-4'>
            <div className='min-h-0 flex-1 space-y-4 overflow-y-auto pe-1'>
              {history.error ? (
                <ErrorState
                  message={String(history.error)}
                  onRetry={() => void history.refetch()}
                />
              ) : history.isPending ? (
                <p className='text-sm text-muted-foreground'>读取历史中…</p>
              ) : messages.length === 0 ? (
                <p className='py-8 text-center text-sm text-muted-foreground'>
                  这个任务还没有消息。
                </p>
              ) : (
                messages.map((message) => (
                  <div
                    key={message.id}
                    className={
                      message.role === 'you'
                        ? 'ms-auto max-w-[85%] rounded-lg border bg-muted px-3 py-2'
                        : 'me-auto max-w-[85%] space-y-2'
                    }
                  >
                    <div className='flex items-center gap-2 text-xs text-muted-foreground'>
                      <span className='font-medium'>
                        {message.role === 'you' ? '你' : 'JAgent'}
                      </span>
                      <span>{formatTime(message.at)}</span>
                    </div>
                    {message.facts ? (
                      <pre className='max-h-40 overflow-auto rounded-md border bg-muted/40 p-2 text-xs whitespace-pre-wrap'>
                        {message.facts}
                      </pre>
                    ) : null}
                    {message.role === 'agent' ? (
                      <MarkdownContent content={message.text} />
                    ) : (
                      <p className='text-sm leading-6 whitespace-pre-wrap'>
                        {message.text}
                      </p>
                    )}
                    {message.documents?.length ? (
                      <DeliveryDocuments documents={message.documents} />
                    ) : null}
                  </div>
                ))
              )}
              {busy ? (
                <p className='text-sm text-muted-foreground'>JAgent 处理中…</p>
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
                    onClick={() => choose(choice.value)}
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
                    onClick={() => decision.mutate('approve')}
                    disabled={decision.isPending}
                  >
                    批准并继续
                  </Button>
                  <Button
                    variant='outline'
                    size='sm'
                    onClick={() => decision.mutate('reject')}
                    disabled={decision.isPending}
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
                placeholder='继续追问，或说下一步要做什么…'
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
      </Main>

      <Dialog open={memoryOpen} onOpenChange={setMemoryOpen}>
        <DialogContent className='sm:max-w-lg'>
          <DialogHeader>
            <DialogTitle>记忆</DialogTitle>
            <DialogDescription>
              收口阶段写进会话的结论，下一轮 Planning
              会把它当提示；事件流仍是唯一真相。
            </DialogDescription>
          </DialogHeader>
          {memory.error ? (
            <ErrorState
              message={String(memory.error)}
              onRetry={() => void memory.refetch()}
            />
          ) : memory.isPending ? (
            <p className='text-sm text-muted-foreground'>读取中…</p>
          ) : !Object.keys(memory.data?.memory ?? {}).length ? (
            <p className='text-sm text-muted-foreground'>
              这个会话还没有记忆。一次请求收口后才会写入 last_conclusion。
            </p>
          ) : (
            <div className='space-y-2'>
              {Object.entries(memory.data?.memory ?? {}).map(([key, value]) => (
                <div key={key}>
                  <p className='font-mono text-xs text-muted-foreground'>
                    {key}
                  </p>
                  <pre className='mt-1 max-h-40 overflow-auto rounded-md bg-muted/40 p-2 text-xs whitespace-pre-wrap'>
                    {value}
                  </pre>
                </div>
              ))}
            </div>
          )}
        </DialogContent>
      </Dialog>
    </>
  )
}
