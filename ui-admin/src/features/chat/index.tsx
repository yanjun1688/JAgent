import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import {
  ArrowUp,
  Bot,
  Check,
  ChevronDown,
  ChevronRight,
  Plus,
  Scissors,
  Sparkles,
  Trash2,
  Wrench,
  X,
} from 'lucide-react'
import { toast } from 'sonner'
import {
  api,
  friendlyErrorMessage,
  type CopilotToolTrace,
} from '@/lib/jagent'
import { AppHeader } from '@/components/layout/app-header'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Textarea } from '@/components/ui/textarea'

const STARTER_PROMPTS = [
  '帮我查看当前所有的运维服务和 API 测试项目',
  '列出目前可用的模型配置与运维脚本',
  '检查最近一次运维故障，并给出排查建议',
  '为我的 API 项目执行合规审计并生成测试用例',
]

function ToolExecutionBar({
  traces,
  onApproveOps,
  onApproveRun,
}: {
  traces: CopilotToolTrace[]
  onApproveOps: (execId: string, decision: 'approve' | 'reject') => void
  onApproveRun: (runId: string, decision: 'approve' | 'reject') => void
}) {
  const [expanded, setExpanded] = useState(false)
  const pendingItems = traces.filter((t) => {
    const d = t.data ?? undefined
    return (
      d?.status === 'awaiting_approval' &&
      (typeof d?.exec_id === 'string' || typeof d?.run_id === 'string')
    )
  })

  return (
    <div className='mb-2 space-y-2'>
      <button
        type='button'
        onClick={() => setExpanded((v) => !v)}
        className='inline-flex items-center gap-1.5 rounded-full border bg-muted/40 px-3 py-1 text-[11px] text-muted-foreground transition-colors hover:bg-muted hover:text-foreground'
      >
        <Wrench className='size-3 text-primary' />
        <span>已调用 {traces.length} 项业务能力</span>
        {expanded ? (
          <ChevronDown className='size-3' />
        ) : (
          <ChevronRight className='size-3' />
        )}
      </button>

      {pendingItems.map((tc, idx) => {
        const execId = typeof tc.data?.exec_id === 'string' ? tc.data.exec_id : ''
        const runId = typeof tc.data?.run_id === 'string' ? tc.data.run_id : ''
        return (
          <div
            key={`pending-${tc.tool}-${idx}`}
            className='flex flex-wrap items-center justify-between gap-2 rounded-lg border border-amber-500/30 bg-amber-500/5 px-3 py-2 text-xs'
          >
            <span>{tc.summary}</span>
            <div className='flex items-center gap-2'>
              <Button
                size='sm'
                className='h-7 text-xs'
                onClick={() =>
                  execId
                    ? onApproveOps(execId, 'approve')
                    : onApproveRun(runId, 'approve')
                }
              >
                <Check className='size-3' />
                批准执行
              </Button>
              <Button
                size='sm'
                variant='outline'
                className='h-7 text-xs'
                onClick={() =>
                  execId
                    ? onApproveOps(execId, 'reject')
                    : onApproveRun(runId, 'reject')
                }
              >
                <X className='size-3' />
                拒绝
              </Button>
            </div>
          </div>
        )
      })}

      {expanded ? (
        <div className='space-y-1.5 rounded-lg border bg-muted/20 p-2.5 text-xs'>
          {traces.map((tc, idx) => (
            <div key={`${tc.tool}-${idx}`} className='space-y-1'>
              <div className='flex items-center justify-between gap-2'>
                <span className='font-mono text-[11px] font-medium'>
                  {tc.tool}
                </span>
                <Badge
                  variant={
                    !tc.ok
                      ? 'destructive'
                      : tc.verified === false
                        ? 'outline'
                        : 'secondary'
                  }
                  className='text-[10px]'
                >
                  {!tc.ok
                    ? '失败'
                    : tc.verified === false
                      ? '待审批'
                      : '已验证'}
                </Badge>
              </div>
              <p className='text-[11px] text-muted-foreground'>
                {tc.verification_detail || tc.summary}
              </p>
            </div>
          ))}
        </div>
      ) : null}
    </div>
  )
}

export function ChatPage() {
  const queryClient = useQueryClient()
  const [activeId, setActiveId] = useState('')
  const [input, setInput] = useState('')
  const [streamUserText, setStreamUserText] = useState('')
  const [streamStatus, setStreamStatus] = useState('')
  const [streamTools, setStreamTools] = useState<CopilotToolTrace[]>([])
  const [streamReply, setStreamReply] = useState('')

  const sessionsQuery = useQuery({
    queryKey: ['copilot-sessions'],
    queryFn: () => api.listCopilotSessions(),
  })

  const sessions = sessionsQuery.data?.sessions ?? []
  const currentSessionId =
    sessions.find((s) => s.session_id === activeId)?.session_id ??
    sessions[0]?.session_id ??
    ''

  const detailQuery = useQuery({
    queryKey: ['copilot-session', currentSessionId],
    queryFn: () => api.getCopilotSession(currentSessionId),
    enabled: Boolean(currentSessionId),
  })

  const createMutation = useMutation({
    mutationFn: (title: string = '') => api.createCopilotSession(title),
    onSuccess: (created) => {
      setActiveId(created.session_id)
      void queryClient.invalidateQueries({ queryKey: ['copilot-sessions'] })
    },
    onError: (err) => toast.error(friendlyErrorMessage(err)),
  })

  const deleteMutation = useMutation({
    mutationFn: (sessionId: string) => api.deleteCopilotSession(sessionId),
    onSuccess: (_res, deletedId) => {
      if (activeId === deletedId) setActiveId('')
      void queryClient.invalidateQueries({ queryKey: ['copilot-sessions'] })
    },
    onError: (err) => toast.error(friendlyErrorMessage(err)),
  })

  const sendMutation = useMutation({
    mutationFn: async (text: string) => {
      setStreamUserText(text)
      setStreamStatus('正在装配上下文并分析意图...')
      setStreamTools([])
      setStreamReply('')
      setInput('')
      let sid = currentSessionId
      if (!sid) {
        const created = await api.createCopilotSession('新对话')
        sid = created.session_id
        setActiveId(sid)
      }
      return api.streamCopilotMessage(sid, text, ({ event, data }) => {
        if (event === 'status') {
          setStreamStatus(String(data.message ?? '处理中...'))
        } else if (event === 'tool_start') {
          setStreamStatus(`正在调用 ${String(data.tool ?? '')}...`)
        } else if (event === 'tool_end') {
          setStreamTools((prev) => [
            ...prev,
            data as unknown as CopilotToolTrace,
          ])
        } else if (event === 'delta') {
          setStreamStatus('')
          setStreamReply((prev) => prev + String(data.text ?? ''))
        }
      })
    },
    onSuccess: (res) => {
      setStreamUserText('')
      setStreamStatus('')
      setStreamTools([])
      setStreamReply('')
      void queryClient.invalidateQueries({ queryKey: ['copilot-sessions'] })
      void queryClient.invalidateQueries({
        queryKey: ['copilot-session', res.session_id],
      })
      void queryClient.invalidateQueries({ queryKey: ['context-sessions'] })
    },
    onError: (err) => {
      setStreamUserText('')
      setStreamStatus('')
      setStreamTools([])
      setStreamReply('')
      toast.error(friendlyErrorMessage(err))
    },
  })

  const compactMutation = useMutation({
    mutationFn: (sessionId: string) => api.compactContextSession(sessionId),
    onSuccess: (res) => {
      toast.success(
        res.compacted
          ? `已压缩 ${res.compacted_events} 条历史消息，节省上下文空间`
          : '当前对话较短，暂无需压缩'
      )
      void queryClient.invalidateQueries({
        queryKey: ['copilot-session', currentSessionId],
      })
    },
    onError: (err) => toast.error(friendlyErrorMessage(err)),
  })

  const approveOpsMutation = useMutation({
    mutationFn: ({
      execId,
      decision,
    }: {
      execId: string
      decision: 'approve' | 'reject'
    }) => api.decideOpsExecution(execId, decision),
    onSuccess: () => toast.success('已处理运维审批'),
    onError: (err) => toast.error(friendlyErrorMessage(err)),
  })

  const approveRunMutation = useMutation({
    mutationFn: ({
      runId,
      decision,
    }: {
      runId: string
      decision: 'approve' | 'reject'
    }) => api.decideStudioRun(runId, decision),
    onSuccess: () => toast.success('已处理 API 测试写审批'),
    onError: (err) => toast.error(friendlyErrorMessage(err)),
  })

  const handleSend = () => {
    const trimmed = input.trim()
    if (!trimmed || sendMutation.isPending) return
    sendMutation.mutate(trimmed)
  }

  const messages = detailQuery.data?.messages ?? []
  const currentTitle = detailQuery.data?.title || '新对话'

  return (
    <div className='flex h-screen flex-col overflow-hidden bg-background'>
      <AppHeader />
      <div className='flex min-h-0 flex-1'>
        {/* 左侧轻量会话栏 */}
        <aside className='hidden w-64 shrink-0 flex-col border-r bg-muted/20 md:flex'>
          <div className='p-3'>
            <Button
              variant='outline'
              className='w-full justify-start gap-2 rounded-xl bg-background shadow-xs'
              onClick={() => createMutation.mutate('新对话')}
              disabled={createMutation.isPending}
            >
              <Plus className='size-4' />
              新对话
            </Button>
          </div>
          <div className='min-h-0 flex-1 space-y-1 overflow-y-auto px-2 pb-3'>
            {sessions.length === 0 ? (
              <p className='px-2 py-4 text-center text-xs text-muted-foreground'>
                暂无历史会话
              </p>
            ) : (
              sessions.map((item) => {
                const active = item.session_id === currentSessionId
                return (
                  <div
                    key={item.session_id}
                    className={`group flex items-center justify-between rounded-lg px-2.5 py-2 text-xs transition-colors ${
                      active
                        ? 'bg-accent font-medium text-accent-foreground'
                        : 'text-muted-foreground hover:bg-muted/60 hover:text-foreground'
                    }`}
                  >
                    <button
                      type='button'
                      onClick={() => setActiveId(item.session_id)}
                      className='min-w-0 flex-1 truncate text-left'
                    >
                      {item.title}
                    </button>
                    <button
                      type='button'
                      onClick={() => deleteMutation.mutate(item.session_id)}
                      title='删除会话'
                      className='ml-1 rounded p-1 opacity-0 transition-opacity hover:bg-background group-hover:opacity-100'
                    >
                      <Trash2 className='size-3.5 text-muted-foreground' />
                    </button>
                  </div>
                )
              })
            )}
          </div>
        </aside>

        {/* 右侧居中通用对话区 */}
        <main className='flex min-w-0 flex-1 flex-col'>
          <div className='flex h-11 shrink-0 items-center justify-between border-b px-4'>
            <div className='flex items-center gap-2 truncate text-sm font-medium'>
              <Sparkles className='size-4 text-primary' />
              <span className='truncate'>{currentTitle}</span>
            </div>
            <div className='flex items-center gap-2'>
              <Button
                size='sm'
                variant='ghost'
                className='h-7 gap-1 text-xs md:hidden'
                onClick={() => createMutation.mutate('新对话')}
              >
                <Plus className='size-3.5' />
                新对话
              </Button>
              {currentSessionId ? (
                <Button
                  size='sm'
                  variant='ghost'
                  className='h-7 gap-1.5 text-xs text-muted-foreground'
                  disabled={compactMutation.isPending}
                  onClick={() => compactMutation.mutate(currentSessionId)}
                >
                  <Scissors className='size-3.5' />
                  压缩历史
                </Button>
              ) : null}
            </div>
          </div>

          <div className='min-h-0 flex-1 overflow-y-auto'>
            <div className='mx-auto flex min-h-full w-full max-w-3xl flex-col px-4 py-6'>
              {messages.length === 0 && !sendMutation.isPending ? (
                <div className='my-auto flex flex-col items-center justify-center gap-6 py-8 text-center'>
                  <div className='flex size-12 items-center justify-center rounded-2xl bg-primary/10 text-primary'>
                    <Bot className='size-6' />
                  </div>
                  <div className='space-y-1.5'>
                    <h1 className='text-xl font-semibold tracking-tight'>
                      有什么可以帮您？
                    </h1>
                    <p className='text-xs text-muted-foreground'>
                      支持直接用自然语言完成服务巡检、故障定位、OpenAPI 审计与接口测试
                    </p>
                  </div>
                  <div className='flex max-w-2xl flex-wrap justify-center gap-2'>
                    {STARTER_PROMPTS.map((p) => (
                      <button
                        key={p}
                        type='button'
                        onClick={() => sendMutation.mutate(p)}
                        className='rounded-full border bg-background px-3.5 py-2 text-xs text-muted-foreground transition-colors hover:border-primary/40 hover:bg-muted/50 hover:text-foreground'
                      >
                        {p}
                      </button>
                    ))}
                  </div>
                </div>
              ) : (
                <div className='space-y-6'>
                  {messages.map((m, idx) =>
                    m.role === 'user' ? (
                      <div key={`u-${idx}`} className='flex justify-end'>
                        <div className='max-w-[80%] rounded-2xl bg-primary px-4 py-2.5 text-sm leading-relaxed text-primary-foreground'>
                          <p className='whitespace-pre-wrap'>{m.content}</p>
                        </div>
                      </div>
                    ) : (
                      <div key={`a-${idx}`} className='flex items-start gap-3'>
                        <div className='mt-0.5 flex size-7 shrink-0 items-center justify-center rounded-full border bg-background text-primary'>
                          <Bot className='size-4' />
                        </div>
                        <div className='min-w-0 flex-1 text-sm leading-relaxed'>
                          {m.tool_calls && m.tool_calls.length > 0 ? (
                            <ToolExecutionBar
                              traces={m.tool_calls}
                              onApproveOps={(execId, decision) =>
                                approveOpsMutation.mutate({ execId, decision })
                              }
                              onApproveRun={(runId, decision) =>
                                approveRunMutation.mutate({ runId, decision })
                              }
                            />
                          ) : null}
                          <p className='whitespace-pre-wrap text-foreground'>
                            {m.content}
                          </p>
                        </div>
                      </div>
                    )
                  )}
                  {sendMutation.isPending ? (
                    <div className='space-y-4'>
                      {streamUserText ? (
                        <div className='flex justify-end'>
                          <div className='max-w-[80%] rounded-2xl bg-primary px-4 py-2.5 text-sm leading-relaxed text-primary-foreground'>
                            <p className='whitespace-pre-wrap'>{streamUserText}</p>
                          </div>
                        </div>
                      ) : null}
                      <div className='flex items-start gap-3'>
                        <div className='mt-0.5 flex size-7 shrink-0 items-center justify-center rounded-full border bg-background text-primary'>
                          <Bot className='size-4 animate-pulse' />
                        </div>
                        <div className='min-w-0 flex-1 text-sm leading-relaxed'>
                          {streamTools.length > 0 ? (
                            <ToolExecutionBar
                              traces={streamTools}
                              onApproveOps={(execId, decision) =>
                                approveOpsMutation.mutate({ execId, decision })
                              }
                              onApproveRun={(runId, decision) =>
                                approveRunMutation.mutate({ runId, decision })
                              }
                            />
                          ) : null}
                          {streamReply ? (
                            <p className='whitespace-pre-wrap text-foreground'>
                              {streamReply}
                            </p>
                          ) : (
                            <span className='text-xs text-muted-foreground'>
                              {streamStatus || '正在思考并调度业务能力...'}
                            </span>
                          )}
                        </div>
                      </div>
                    </div>
                  ) : null}
                </div>
              )}
            </div>
          </div>

          {/* 底部居中通用圆角输入框 */}
          <div className='shrink-0 px-4 pb-5 pt-2'>
            <div className='mx-auto w-full max-w-3xl rounded-2xl border bg-background p-2.5 shadow-sm focus-within:ring-1 focus-within:ring-ring'>
              <Textarea
                rows={2}
                value={input}
                onChange={(e) => setInput(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === 'Enter' && !e.shiftKey) {
                    e.preventDefault()
                    handleSend()
                  }
                }}
                placeholder='给 JAgent 发送消息，直接调用测试、运维与上下文能力...'
                className='min-h-[48px] resize-none border-0 bg-transparent p-1.5 text-sm shadow-none focus-visible:ring-0'
              />
              <div className='mt-1 flex items-center justify-between px-1'>
                <span className='text-[11px] text-muted-foreground'>
                  Enter 发送 · Shift + Enter 换行
                </span>
                <Button
                  size='icon'
                  className='size-8 rounded-full'
                  onClick={handleSend}
                  disabled={sendMutation.isPending || !input.trim()}
                  title='发送'
                >
                  <ArrowUp className='size-4' />
                </Button>
              </div>
            </div>
          </div>
        </main>
      </div>
    </div>
  )
}
