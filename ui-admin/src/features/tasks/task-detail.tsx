import { useEffect, useRef, useState } from 'react'
import { Link } from '@tanstack/react-router'
import { useMutation, useQuery } from '@tanstack/react-query'
import { ArrowUpRight, MessageSquare, Send } from 'lucide-react'
import { toast } from 'sonner'
import { api, type ChatReply } from '@/lib/jagent'
import { formatTime } from '@/lib/format'
import { AppHeader } from '@/components/layout/app-header'
import { Main } from '@/components/layout/main'
import { PageHeader } from '@/components/page-header'
import { ErrorState } from '@/components/error-state'
import { Button } from '@/components/ui/button'
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from '@/components/ui/card'
import { Textarea } from '@/components/ui/textarea'

type UiMessage = {
  id: string
  role: 'you' | 'agent'
  text: string
  facts?: string
  at: number
}

export function TaskDetail({ sessionId }: { sessionId: string }) {
  const history = useQuery({
    queryKey: ['messages', sessionId],
    queryFn: () => api.sessionMessages(sessionId),
  })
  const sessions = useQuery({
    queryKey: ['sessions'],
    queryFn: () => api.listSessions(),
    staleTime: 15_000,
  })

  const [messages, setMessages] = useState<UiMessage[]>([])
  const [input, setInput] = useState('')
  const [busy, setBusy] = useState(false)
  const [pending, setPending] = useState<ChatReply | null>(null)
  const [lastInput, setLastInput] = useState('')
  const [runId, setRunId] = useState<string | null>(null)
  const [gate, setGate] = useState<{ runId: string; what: string } | null>(null)
  const loaded = useRef(false)
  const bottomRef = useRef<HTMLDivElement>(null)

  useEffect(() => {
    if (!history.data || loaded.current) return
    loaded.current = true
    setMessages(
      history.data.messages.map((message) => ({
        id: `${message.seq}`,
        role: message.role === 'user' ? 'you' : 'agent',
        text: message.text,
        facts: message.facts || undefined,
        at: message.at,
      })),
    )
  }, [history.data])

  useEffect(() => {
    bottomRef.current?.scrollIntoView({ block: 'end' })
  }, [messages.length, busy, pending, gate])

  const session = sessions.data?.sessions.find((row) => row.session_id === sessionId)

  useEffect(() => {
    if (!runId && session?.last_run_id) setRunId(session.last_run_id)
  }, [runId, session?.last_run_id])

  const decision = useMutation({
    mutationFn: (value: 'approve' | 'reject') =>
      api.decide(gate?.runId ?? '', value),
    onSuccess: (reply) => {
      setGate(null)
      applyReply(reply)
    },
    onError: (error) => toast.error(String(error)),
  })

  async function send(text: string, answers?: Record<string, string>, label?: string) {
    const trimmed = text.trim()
    if (!trimmed || busy) return
    setBusy(true)
    setPending(null)
    setMessages((current) => [
      ...current,
      {
        id: `local-${Date.now()}`,
        role: 'you',
        text: label ?? trimmed,
        at: Date.now() / 1000,
      },
    ])
    setInput('')
    setLastInput(trimmed)
    try {
      const reply = await api.chat(trimmed, answers, sessionId)
      if (reply.run_id) setRunId(reply.run_id)
      applyReply(reply)
    } catch (error) {
      toast.error(String(error))
    } finally {
      setBusy(false)
    }
  }

  function applyReply(reply: ChatReply) {
    const facts = reply.delivery?.facts?.trim()
    const text = reply.delivery?.interpretation?.trim() || reply.message?.trim() || ''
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
    if (reply.run_id) setRunId(reply.run_id)
    if (reply.status === 'needs_input') setPending(reply)
    if (reply.approval && reply.run_id) {
      setGate({ runId: reply.run_id, what: reply.approval.what })
    }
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
            description={`${sessionId}${session ? ` · ${session.turns} 轮 / ${session.runs} 次运行` : ''}`}
            actions={
              runId ? (
                <Button variant='outline' size='sm' asChild>
                  <Link to='/runs/$runId' params={{ runId }}>
                    最近运行
                    <ArrowUpRight className='size-4' />
                  </Link>
                </Button>
              ) : undefined
            }
          />
        </div>

        <Card className='flex min-h-0 flex-1 flex-col'>
          <CardHeader className='shrink-0 border-b py-3'>
            <CardTitle className='flex items-center gap-2 text-base'>
              <MessageSquare className='size-4' />
              对话
            </CardTitle>
            <CardDescription>历史消息来自事件流；发送后直接接在新的运行上。</CardDescription>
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
                    <p className='text-sm leading-6 whitespace-pre-wrap'>{message.text}</p>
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
                  if (event.key === 'Enter' && (event.metaKey || event.ctrlKey)) {
                    event.preventDefault()
                    void send(input)
                  }
                }}
              />
              <Button onClick={() => void send(input)} disabled={busy || !input.trim()}>
                <Send className='size-4' />
                发送
              </Button>
            </div>
          </CardContent>
        </Card>
      </Main>
    </>
  )
}
