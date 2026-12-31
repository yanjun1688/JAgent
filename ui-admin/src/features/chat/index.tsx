import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import {
  Bot,
  Check,
  ChevronDown,
  ChevronRight,
  Layers,
  MessageSquarePlus,
  PanelRightClose,
  PanelRightOpen,
  Scissors,
  Send,
  Sparkles,
  Trash2,
  User,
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
import { Main } from '@/components/layout/main'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card'
import { Textarea } from '@/components/ui/textarea'

const STARTER_PROMPTS = [
  '帮我查看当前所有的运维服务和 API 测试项目',
  '列出目前可用的 BYO-LLM 模型与运维 Runbook',
  '检查最近一次运维故障或异常，并给出排查建议',
  '为我的 API 项目执行合规审计并生成测试用例',
]

function ToolCallCard({
  trace,
  onApproveOps,
  onApproveRun,
}: {
  trace: CopilotToolTrace
  onApproveOps: (execId: string, decision: 'approve' | 'reject') => void
  onApproveRun: (runId: string, decision: 'approve' | 'reject') => void
}) {
  const [open, setOpen] = useState(false)
  const data = trace.data ?? undefined
  const awaitingApproval = data?.status === 'awaiting_approval'
  const execId = typeof data?.exec_id === 'string' ? data.exec_id : ''
  const runId = typeof data?.run_id === 'string' ? data.run_id : ''

  return (
    <div className='rounded-md border bg-muted/30 p-2 text-xs'>
      <div className='flex items-center justify-between gap-2'>
        <button
          type='button'
          onClick={() => setOpen((v) => !v)}
          className='flex items-center gap-1.5 text-left font-mono font-medium hover:underline'
        >
          {open ? (
            <ChevronDown className='size-3.5' />
          ) : (
            <ChevronRight className='size-3.5' />
          )}
          <Wrench className='size-3 text-primary' />
          <span>{trace.tool}</span>
        </button>
        <Badge variant={trace.ok ? 'secondary' : 'destructive'}>
          {trace.ok ? '成功' : '失败'}
        </Badge>
      </div>
      <p className='mt-1 text-[11px] text-muted-foreground'>{trace.summary}</p>
      {awaitingApproval && (execId || runId) ? (
        <div className='mt-2 flex items-center gap-2'>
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
      ) : null}
      {open ? (
        <pre className='mt-2 max-h-48 overflow-auto rounded bg-background p-2 font-mono text-[10px]'>
          {JSON.stringify(
            { args: trace.args, data: trace.data, error: trace.error },
            null,
            2
          )}
        </pre>
      ) : null}
    </div>
  )
}

export function ChatPage() {
  const queryClient = useQueryClient()
  const [activeId, setActiveId] = useState('')
  const [input, setInput] = useState('')
  const [showContext, setShowContext] = useState(true)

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
      let sid = currentSessionId
      if (!sid) {
        const created = await api.createCopilotSession(text.slice(0, 28))
        sid = created.session_id
        setActiveId(sid)
      }
      return api.sendCopilotMessage(sid, text)
    },
    onSuccess: (res) => {
      setInput('')
      void queryClient.invalidateQueries({ queryKey: ['copilot-sessions'] })
      void queryClient.invalidateQueries({
        queryKey: ['copilot-session', res.session_id],
      })
      void queryClient.invalidateQueries({ queryKey: ['context-sessions'] })
    },
    onError: (err) => toast.error(friendlyErrorMessage(err)),
  })

  const compactMutation = useMutation({
    mutationFn: (sessionId: string) => api.compactContextSession(sessionId),
    onSuccess: (res) => {
      toast.success(
        res.compacted
          ? `压缩完成：折叠 ${res.compacted_events} 条事件`
          : '当前会话尚无需要压缩的历史事件'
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
  const ctx = detailQuery.data?.context

  return (
    <>
      <AppHeader />
      <Main fluid className='flex h-[calc(100vh-4rem)] flex-col gap-3'>
        <div className='flex items-center justify-between'>
          <div>
            <h1 className='flex items-center gap-2 text-lg font-semibold'>
              <Sparkles className='size-5 text-primary' />
              AI 对话控制台
            </h1>
            <p className='text-xs text-muted-foreground'>
              用自然语言调用运维巡检、故障排查、API 验真与 DSH 上下文压缩
            </p>
          </div>
          <Button
            size='sm'
            variant='outline'
            onClick={() => setShowContext((v) => !v)}
          >
            {showContext ? (
              <PanelRightClose className='size-4' />
            ) : (
              <PanelRightOpen className='size-4' />
            )}
            {showContext ? '隐藏 DSH 上下文' : '显示 DSH 上下文'}
          </Button>
        </div>

        <div className='grid min-h-0 flex-1 grid-cols-1 gap-3 lg:grid-cols-12'>
          {/* 左侧会话列表 */}
          <Card className='flex min-h-0 flex-col lg:col-span-3'>
            <CardHeader className='flex flex-row items-center justify-between pb-2'>
              <CardTitle className='text-sm'>会话列表</CardTitle>
              <Button
                size='sm'
                onClick={() => createMutation.mutate('新对话')}
                disabled={createMutation.isPending}
              >
                <MessageSquarePlus className='size-3.5' />
                新建对话
              </Button>
            </CardHeader>
            <CardContent className='min-h-0 flex-1 space-y-1.5 overflow-y-auto'>
              {sessions.length === 0 ? (
                <p className='text-xs text-muted-foreground'>
                  点击“新建对话”或直接发送消息即可开始。
                </p>
              ) : (
                sessions.map((item) => {
                  const active = item.session_id === currentSessionId
                  return (
                    <div
                      key={item.session_id}
                      className={`group flex items-center justify-between rounded-md border p-2 transition-colors ${
                        active
                          ? 'border-primary bg-primary/5'
                          : 'border-border hover:bg-muted/50'
                      }`}
                    >
                      <button
                        type='button'
                        onClick={() => setActiveId(item.session_id)}
                        className='min-w-0 flex-1 text-left'
                      >
                        <div className='truncate text-xs font-medium'>
                          {item.title}
                        </div>
                        <div className='mt-0.5 flex items-center gap-2 text-[10px] text-muted-foreground'>
                          <span>{item.message_count} 条消息</span>
                          {item.latest_prefix_hash ? (
                            <span className='font-mono'>
                              #{item.latest_prefix_hash.slice(0, 8)}
                            </span>
                          ) : null}
                        </div>
                      </button>
                      <Button
                        size='icon'
                        variant='ghost'
                        className='size-6 opacity-0 group-hover:opacity-100'
                        onClick={() => deleteMutation.mutate(item.session_id)}
                        title='删除会话'
                      >
                        <Trash2 className='size-3.5 text-muted-foreground' />
                      </Button>
                    </div>
                  )
                })
              )}
            </CardContent>
          </Card>

          {/* 中间对话区 */}
          <Card
            className={`flex min-h-0 flex-col ${
              showContext ? 'lg:col-span-6' : 'lg:col-span-9'
            }`}
          >
            <CardContent className='flex min-h-0 flex-1 flex-col gap-3 pt-4'>
              <div className='min-h-0 flex-1 space-y-3 overflow-y-auto pr-1'>
                {messages.length === 0 ? (
                  <div className='flex h-full flex-col items-center justify-center gap-4 text-center'>
                    <div className='rounded-full bg-primary/10 p-3 text-primary'>
                      <Bot className='size-6' />
                    </div>
                    <div>
                      <p className='text-sm font-medium'>
                        你好，我是 JAgent AI Copilot
                      </p>
                      <p className='mt-1 text-xs text-muted-foreground'>
                        可以直接用自然语言执行运维巡检、故障调查、OpenAPI 审计与接口测试
                      </p>
                    </div>
                    <div className='grid max-w-xl grid-cols-1 gap-2 sm:grid-cols-2'>
                      {STARTER_PROMPTS.map((p) => (
                        <button
                          key={p}
                          type='button'
                          onClick={() => sendMutation.mutate(p)}
                          className='rounded-md border p-2.5 text-left text-xs transition-colors hover:bg-muted/60'
                        >
                          {p}
                        </button>
                      ))}
                    </div>
                  </div>
                ) : (
                  messages.map((m, idx) => (
                    <div
                      key={`${m.role}-${idx}`}
                      className={`flex gap-2.5 ${
                        m.role === 'user' ? 'justify-end' : 'justify-start'
                      }`}
                    >
                      {m.role === 'assistant' ? (
                        <div className='mt-0.5 flex size-7 shrink-0 items-center justify-center rounded-full bg-primary/10 text-primary'>
                          <Bot className='size-4' />
                        </div>
                      ) : null}
                      <div
                        className={`max-w-[85%] space-y-2 rounded-lg px-3 py-2 text-xs ${
                          m.role === 'user'
                            ? 'bg-primary text-primary-foreground'
                            : 'border bg-card'
                        }`}
                      >
                        {m.tool_calls && m.tool_calls.length > 0 ? (
                          <div className='space-y-1.5'>
                            {m.tool_calls.map((tc, tIdx) => (
                              <ToolCallCard
                                key={`${tc.tool}-${tIdx}`}
                                trace={tc}
                                onApproveOps={(execId, decision) =>
                                  approveOpsMutation.mutate({ execId, decision })
                                }
                                onApproveRun={(runId, decision) =>
                                  approveRunMutation.mutate({ runId, decision })
                                }
                              />
                            ))}
                          </div>
                        ) : null}
                        <p className='whitespace-pre-wrap leading-relaxed'>
                          {m.content}
                        </p>
                      </div>
                      {m.role === 'user' ? (
                        <div className='mt-0.5 flex size-7 shrink-0 items-center justify-center rounded-full bg-muted'>
                          <User className='size-4' />
                        </div>
                      ) : null}
                    </div>
                  ))
                )}
              </div>

              <div className='flex items-end gap-2 border-t pt-3'>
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
                  placeholder='输入自然语言指令（Enter 发送，Shift+Enter 换行）...'
                  className='min-h-[56px] resize-none text-xs'
                />
                <Button
                  onClick={handleSend}
                  disabled={sendMutation.isPending || !input.trim()}
                >
                  <Send className='size-4' />
                  {sendMutation.isPending ? '执行中...' : '发送'}
                </Button>
              </div>
            </CardContent>
          </Card>

          {/* 右侧 DSH 上下文实时面板 */}
          {showContext ? (
            <Card className='flex min-h-0 flex-col lg:col-span-3'>
              <CardHeader className='flex flex-row items-center justify-between pb-2'>
                <CardTitle className='flex items-center gap-1.5 text-sm'>
                  <Layers className='size-4 text-primary' />
                  DSH 上下文
                </CardTitle>
                {currentSessionId ? (
                  <Button
                    size='sm'
                    variant='outline'
                    className='h-7 text-xs'
                    disabled={compactMutation.isPending}
                    onClick={() => compactMutation.mutate(currentSessionId)}
                  >
                    <Scissors className='size-3' />
                    /compact
                  </Button>
                ) : null}
              </CardHeader>
              <CardContent className='min-h-0 flex-1 space-y-3 overflow-y-auto text-xs'>
                {ctx ? (
                  <>
                    <div className='space-y-1 rounded-md border bg-muted/30 p-2.5'>
                      <div className='flex justify-between'>
                        <span className='text-muted-foreground'>Prefix Hash</span>
                        <span className='font-mono font-medium'>
                          {ctx.latest_prefix_hash || 'N/A'}
                        </span>
                      </div>
                      <div className='flex justify-between'>
                        <span className='text-muted-foreground'>唯一前缀数</span>
                        <span className='font-mono'>
                          {ctx.unique_prefix_hashes}
                        </span>
                      </div>
                      <div className='flex justify-between'>
                        <span className='text-muted-foreground'>估算 Tokens</span>
                        <span className='font-mono'>{ctx.total_tokens_est}</span>
                      </div>
                      <div className='flex justify-between'>
                        <span className='text-muted-foreground'>压缩次数</span>
                        <span className='font-mono'>{ctx.compactions_count}</span>
                      </div>
                    </div>

                    <div className='space-y-1.5'>
                      <div className='font-medium text-muted-foreground'>
                        Prompt 分段 ({ctx.sections.length})
                      </div>
                      {ctx.sections.map((sec) => (
                        <div
                          key={`${sec.order}-${sec.name}`}
                          className='flex items-center justify-between rounded border px-2 py-1.5'
                        >
                          <div className='min-w-0 flex-1'>
                            <div className='truncate font-mono text-[11px]'>
                              {sec.name}
                            </div>
                            <div className='text-[10px] text-muted-foreground'>
                              order={sec.order} · {sec.tokens_est} tok
                            </div>
                          </div>
                          <Badge
                            variant={sec.is_dynamic ? 'outline' : 'secondary'}
                            className='text-[10px]'
                          >
                            {sec.is_dynamic ? '动态' : '静态'}
                          </Badge>
                        </div>
                      ))}
                    </div>
                  </>
                ) : (
                  <p className='text-muted-foreground'>
                    发送消息后将实时展示 Prefix Hash 与分段构成。
                  </p>
                )}
              </CardContent>
            </Card>
          ) : null}
        </div>
      </Main>
    </>
  )
}
