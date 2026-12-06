import { useEffect, useRef, useState } from 'react'
import { Link } from '@tanstack/react-router'
import { useQuery } from '@tanstack/react-query'
import { ArrowUpRight, Plus, Send, Sparkles } from 'lucide-react'
import { toast } from 'sonner'
import { api, type ChatReply } from '@/lib/jagent'
import { statusLabel } from '@/lib/format'
import { summarizeRollup } from '@/lib/verdicts'
import { AppHeader } from '@/components/layout/app-header'
import { Main } from '@/components/layout/main'
import { VerdictBadge } from '@/components/verdict-badge'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card'
import { Textarea } from '@/components/ui/textarea'

/**
 * 首页 = 对话框。
 *
 * 这是唯一的入口：说一句话，它决定是去跑测试、调工具，还是回答。
 * 右侧只显示「本次运行」——执行状态、测试结论、报告摘要；细节点进运行详情。
 */

type UiMessage = {
  id: string
  role: 'you' | 'agent'
  text: string
  facts?: string
  at: number
}

const EXAMPLES = [
  '把 JAgent Store 的订单主链路验一遍',
  '调 test.run 跑 plan_44f0e0f4，告诉我结果',
  '这个接口 500 了，帮我查一下原因',
]

export function ChatHome() {
  const [sessionId, setSessionId] = useState('')
  const [messages, setMessages] = useState<UiMessage[]>([])
  const [input, setInput] = useState('')
  const [busy, setBusy] = useState(false)
  const [lastInput, setLastInput] = useState('')
  const [pending, setPending] = useState<ChatReply | null>(null)
  const [gate, setGate] = useState<{ runId: string; what: string } | null>(null)
  const [lastRunId, setLastRunId] = useState('')
  const bottomRef = useRef<HTMLDivElement>(null)

  useEffect(() => {
    bottomRef.current?.scrollIntoView({ block: 'end' })
  }, [messages.length, busy, pending, gate])

  const runQuery = useQuery({
    queryKey: ['chat-run', lastRunId],
    queryFn: () => api.getRun(lastRunId),
    enabled: Boolean(lastRunId),
    refetchInterval: 3000,
  })
  const verdictQuery = useQuery({
    queryKey: ['chat-verdict', lastRunId],
    queryFn: () => api.verdicts({ runId: lastRunId }),
    enabled: Boolean(lastRunId),
    refetchInterval: 5000,
  })
  const reportQuery = useQuery({
    queryKey: ['chat-report', lastRunId],
    queryFn: () => api.runTestReport(lastRunId),
    enabled: Boolean(lastRunId),
    retry: false,
  })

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
    if (reply.run_id) setLastRunId(reply.run_id)
    if (reply.status === 'needs_input') setPending(reply)
    if (reply.approval && reply.run_id) {
      setGate({ runId: reply.run_id, what: reply.approval.what })
    } else {
      setGate(null)
    }
  }

  async function send(raw: string, answers?: Record<string, string>, label?: string) {
    const text = raw.trim()
    if (!text || busy) return
    setBusy(true)
    setPending(null)
    setMessages((current) => [
      ...current,
      { id: `you-${Date.now()}`, role: 'you', text: label ?? text, at: Date.now() / 1000 },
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
    } catch (error) {
      toast.error(String(error))
    } finally {
      setBusy(false)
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

  const report = reportQuery.data
  const rollup = verdictQuery.data?.rollup

  return (
    <>
      <AppHeader />
      <Main fixed className='flex min-h-0 flex-1 flex-col gap-3'>
        <div className='grid min-h-0 flex-1 gap-3 lg:grid-cols-[minmax(0,1fr)_320px]'>
          <Card className='flex min-h-0 flex-col'>
            <CardHeader className='shrink-0 flex-row items-center justify-between border-b py-3'>
              <CardTitle className='text-base'>对话</CardTitle>
              <Button variant='ghost' size='sm' onClick={reset} disabled={busy}>
                <Plus className='size-4' />
                新对话
              </Button>
            </CardHeader>
            <CardContent className='flex min-h-0 flex-1 flex-col gap-3 pt-4'>
              <div className='min-h-0 flex-1 space-y-4 overflow-y-auto pe-1'>
                {messages.length === 0 ? (
                  <div className='space-y-3 py-8 text-center'>
                    <p className='text-sm font-medium'>说一句话开始</p>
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
                      <p className='text-sm leading-6 whitespace-pre-wrap'>{message.text}</p>
                    </div>
                  ))
                )}
                {busy ? <p className='text-sm text-muted-foreground'>JAgent 处理中…</p> : null}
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
                        void send(lastInput, { [pending?.slot ?? '']: choice.value }, choice.value)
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
                    <Button size='sm' onClick={() => decide('approve')} disabled={busy}>
                      批准并继续
                    </Button>
                    <Button variant='outline' size='sm' onClick={() => decide('reject')} disabled={busy}>
                      拒绝
                    </Button>
                  </div>
                </div>
              ) : null}

              <div className='flex shrink-0 items-end gap-2 border-t pt-3'>
                <Textarea
                  rows={2}
                  value={input}
                  placeholder='说你要做什么：跑测试、查问题、调工具…（Ctrl+Enter 发送）'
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

          <aside className='hidden min-h-0 overflow-y-auto lg:block'>
            <Card>
              <CardHeader className='py-3'>
                <CardTitle className='text-base'>本次运行</CardTitle>
              </CardHeader>
              <CardContent className='space-y-3 text-sm'>
                {!lastRunId ? (
                  <p className='text-muted-foreground'>还没有运行。说一句话，它会在需要时执行。</p>
                ) : (
                  <>
                    <div className='flex items-center justify-between'>
                      <span className='text-muted-foreground'>执行</span>
                      <span>{runQuery.data ? statusLabel(runQuery.data.status) : '读取中…'}</span>
                    </div>
                    <div className='flex items-center justify-between'>
                      <span className='text-muted-foreground'>测试结论</span>
                      <VerdictBadge outcome={rollup?.outcome} />
                    </div>
                    <p className='text-xs text-muted-foreground'>
                      {summarizeRollup(rollup).detail}
                    </p>
                    {report?.found ? (
                      <p className='text-xs text-muted-foreground'>
                        报告：{report.summary}
                        {report.status_verdict === 'failed' ? '（未通过）' : ''}
                      </p>
                    ) : (
                      <p className='text-xs text-muted-foreground'>这次执行没有测试报告。</p>
                    )}
                    <div className='flex flex-wrap gap-2'>
                      <Button size='sm' variant='outline' asChild>
                        <Link to='/runs/$runId' params={{ runId: lastRunId }}>
                          打开详情
                          <ArrowUpRight className='size-4' />
                        </Link>
                      </Button>
                      <Button size='sm' variant='ghost' asChild>
                        <Link to='/logs'>看日志</Link>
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
