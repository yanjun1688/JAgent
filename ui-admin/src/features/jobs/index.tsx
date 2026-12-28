import { useEffect, useState } from 'react'
import { Link } from '@tanstack/react-router'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import {
  Activity,
  ArrowUpRight,
  Layers,
  Play,
  RefreshCw,
  ShieldAlert,
  Square,
} from 'lucide-react'
import { toast } from 'sonner'
import { api, friendlyErrorMessage, type JobView } from '@/lib/jagent'
import { cn } from '@/lib/utils'
import { useDeveloperMode } from '@/context/developer-mode-context'
import { DebugInfoBox } from '@/components/debug-info-box'
import { AppHeader } from '@/components/layout/app-header'
import { Main } from '@/components/layout/main'
import { StatusBadge } from '@/components/status-badge'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card'
import { Input } from '@/components/ui/input'
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select'
import { Textarea } from '@/components/ui/textarea'

type SseFrame = {
  seq: string
  type: string
  at: string
}

const STREAM_EVENT_TYPES = [
  'job.started',
  'job.epoch_started',
  'run.started',
  'plan.proposed',
  'plan.frozen',
  'step.started',
  'step.finished',
  'run.completed',
  'job.checkpoint',
  'job.rollup',
  'job.decided',
  'job.finished',
]

export function JobsPanel() {
  const { devMode } = useDeveloperMode()
  const queryClient = useQueryClient()
  const [goal, setGoal] = useState('')
  const [maxEpochs, setMaxEpochs] = useState('5')
  const [selectedId, setSelectedId] = useState('')
  const [clarifyText, setClarifyText] = useState('')
  const [sseByJob, setSseByJob] = useState<Record<string, SseFrame[]>>({})

  const listQuery = useQuery({
    queryKey: ['jobs'],
    queryFn: () => api.listJobs(50),
    refetchInterval: 10000,
  })

  const jobs = listQuery.data?.jobs ?? []
  const activeJobId = selectedId || jobs[0]?.job_id || ''

  const detailQuery = useQuery({
    queryKey: ['job', activeJobId],
    queryFn: () => api.getJob(activeJobId),
    enabled: Boolean(activeJobId),
    refetchInterval: (q) => (q.state.data?.terminal ? false : 3000),
  })

  const activeJob: JobView | undefined =
    detailQuery.data ?? jobs.find((j) => j.job_id === activeJobId)
  const isTerminal = activeJob?.terminal ?? false

  useEffect(() => {
    if (!activeJobId || isTerminal) return
    const es = new EventSource(api.jobStreamUrl(activeJobId, 0))
    const handleEvent = (ev: MessageEvent<string>) => {
      let typeName = ev.type
      try {
        const parsed = JSON.parse(ev.data) as { type?: string }
        if (parsed.type) typeName = parsed.type
      } catch {
        // keep event name
      }
      const frame: SseFrame = {
        seq: ev.lastEventId || '-',
        type: typeName,
        at: new Date().toLocaleTimeString(),
      }
      setSseByJob((prev) => {
        const current = prev[activeJobId] ?? []
        if (
          frame.seq !== '-' &&
          current.some((item) => item.seq === frame.seq)
        ) {
          return prev
        }
        return { ...prev, [activeJobId]: [...current, frame].slice(-40) }
      })
      void queryClient.invalidateQueries({ queryKey: ['job', activeJobId] })
      void queryClient.invalidateQueries({ queryKey: ['jobs'] })
      if (typeName === 'job.finished') {
        es.close()
      }
    }

    for (const eventName of STREAM_EVENT_TYPES) {
      es.addEventListener(eventName, handleEvent as EventListener)
    }
    es.onerror = () => {
      es.close()
    }
    return () => {
      es.close()
    }
  }, [activeJobId, isTerminal, queryClient])

  const createMutation = useMutation({
    mutationFn: () => api.createJob(goal.trim(), Number(maxEpochs), true),
    onSuccess: (created) => {
      setGoal('')
      setClarifyText('')
      setSelectedId(created.job_id)
      void queryClient.invalidateQueries({ queryKey: ['jobs'] })
      toast.success(
        devMode ? `已后台启动 ${created.job_id}` : '已在后台启动多轮任务'
      )
    },
    onError: (err) => toast.error(friendlyErrorMessage(err)),
  })

  const decideMutation = useMutation({
    mutationFn: async (decision: 'approve' | 'reject') => {
      const targetId = activeJobId
      await api.decideJob(targetId, decision, true)
      return targetId
    },
    onSuccess: (targetId) => {
      void queryClient.invalidateQueries({ queryKey: ['job', targetId] })
      void queryClient.invalidateQueries({ queryKey: ['jobs'] })
    },
    onError: (err) => toast.error(friendlyErrorMessage(err)),
  })

  const answerMutation = useMutation({
    mutationFn: async () => {
      const targetId = activeJobId
      await api.answerJob(targetId, clarifyText.trim(), true)
      return targetId
    },
    onSuccess: (targetId) => {
      setClarifyText('')
      void queryClient.invalidateQueries({ queryKey: ['job', targetId] })
      void queryClient.invalidateQueries({ queryKey: ['jobs'] })
    },
    onError: (err) => toast.error(friendlyErrorMessage(err)),
  })

  const cancelMutation = useMutation({
    mutationFn: async () => {
      const targetId = activeJobId
      await api.cancelJob(targetId, 'cancelled from jobs panel')
      return targetId
    },
    onSuccess: (targetId) => {
      void queryClient.invalidateQueries({ queryKey: ['job', targetId] })
      void queryClient.invalidateQueries({ queryKey: ['jobs'] })
      toast.success('已发送停止请求')
    },
    onError: (err) => toast.error(friendlyErrorMessage(err)),
  })

  const liveFrames = sseByJob[activeJobId] ?? []

  return (
    <>
      <AppHeader />
      <Main fixed fluid className='flex min-h-0 flex-1 flex-col gap-3'>
        <div className='grid min-h-0 flex-1 gap-3 lg:grid-cols-[320px_minmax(0,1fr)]'>
          {/* 左栏：后台发起 + Job 列表 */}
          <div className='flex min-h-0 flex-col gap-3'>
            <Card className='shrink-0'>
              <CardHeader className='border-b py-3'>
                <CardTitle className='flex items-center gap-2 text-sm font-semibold'>
                  <Layers className='size-4' />
                  新建多轮任务（异步）
                </CardTitle>
              </CardHeader>
              <CardContent className='space-y-3 pt-3'>
                <Textarea
                  rows={3}
                  value={goal}
                  onChange={(e) => setGoal(e.target.value)}
                  placeholder='描述一个需要跨多轮探索与交付的宏观目标…'
                />
                <div className='flex items-center justify-between gap-2'>
                  <div className='flex items-center gap-2'>
                    <span className='text-xs text-muted-foreground'>
                      最大轮次
                    </span>
                    <Select value={maxEpochs} onValueChange={setMaxEpochs}>
                      <SelectTrigger className='h-8 w-20 text-xs'>
                        <SelectValue />
                      </SelectTrigger>
                      <SelectContent>
                        <SelectItem value='1'>1 轮</SelectItem>
                        <SelectItem value='2'>2 轮</SelectItem>
                        <SelectItem value='3'>3 轮</SelectItem>
                        <SelectItem value='4'>4 轮</SelectItem>
                        <SelectItem value='5'>5 轮</SelectItem>
                        <SelectItem value='6'>6 轮</SelectItem>
                      </SelectContent>
                    </Select>
                  </div>
                  <Button
                    size='sm'
                    disabled={!goal.trim() || createMutation.isPending}
                    onClick={() => createMutation.mutate()}
                  >
                    <Play className='size-3.5' />
                    后台启动
                  </Button>
                </div>
              </CardContent>
            </Card>

            <Card className='flex min-h-0 flex-1 flex-col'>
              <CardHeader className='shrink-0 flex-row items-center justify-between border-b py-2.5'>
                <CardTitle className='text-sm font-semibold'>
                  任务队列（{jobs.length}）
                </CardTitle>
                <Button
                  variant='ghost'
                  size='sm'
                  className='h-7 px-2'
                  onClick={() => void listQuery.refetch()}
                >
                  <RefreshCw className='size-3.5' />
                </Button>
              </CardHeader>
              <CardContent className='min-h-0 flex-1 space-y-1.5 overflow-y-auto p-2'>
                {jobs.length === 0 ? (
                  <p className='px-2 py-8 text-center text-xs text-muted-foreground'>
                    暂无多轮任务，请在上方发起。
                  </p>
                ) : (
                  jobs.map((job) => {
                    const selected = job.job_id === activeJobId
                    return (
                      <button
                        key={job.job_id}
                        type='button'
                        onClick={() => {
                          setSelectedId(job.job_id)
                          setClarifyText('')
                        }}
                        className={cn(
                          'flex w-full flex-col gap-1.5 rounded-md border p-2.5 text-left transition-colors',
                          selected
                            ? 'border-primary/50 bg-accent'
                            : 'hover:bg-muted/50'
                        )}
                      >
                        <div className='flex items-center justify-between gap-2'>
                          <span className='text-[11px] text-muted-foreground'>
                            {devMode ? (
                              <span className='font-mono'>{job.job_id}</span>
                            ) : (
                              `第 ${job.epochs_used}/${job.max_epochs} 轮`
                            )}
                          </span>
                          <StatusBadge status={job.status} />
                        </div>
                        <p className='line-clamp-2 text-xs font-medium'>
                          {job.goal}
                        </p>
                        {devMode ? (
                          <span className='text-[11px] text-muted-foreground'>
                            Epoch {job.epochs_used}/{job.max_epochs}
                          </span>
                        ) : null}
                      </button>
                    )
                  })
                )}
              </CardContent>
            </Card>
          </div>

          {/* 右栏：Job 详情 + SSE 实时事件 + Epoch Checkpoint */}
          <Card className='flex min-h-0 flex-col'>
            {!activeJob ? (
              <CardContent className='flex flex-1 items-center justify-center text-sm text-muted-foreground'>
                选择或创建一个多轮任务以查看实时进展。
              </CardContent>
            ) : (
              <>
                <CardHeader className='shrink-0 border-b py-3'>
                  <div className='flex flex-wrap items-start justify-between gap-3'>
                    <div className='space-y-1'>
                      <div className='flex items-center gap-2'>
                        {devMode ? (
                          <span className='font-mono text-xs text-muted-foreground'>
                            {activeJob.job_id}
                          </span>
                        ) : null}
                        <StatusBadge status={activeJob.status} />
                        <Badge variant='outline' className='text-[11px]'>
                          第 {activeJob.epochs_used}/{activeJob.max_epochs} 轮
                        </Badge>
                      </div>
                      <CardTitle className='text-base leading-6'>
                        {activeJob.goal}
                      </CardTitle>
                      {activeJob.reason ? (
                        <p className='text-xs text-muted-foreground'>
                          结论/原因：{activeJob.reason}
                        </p>
                      ) : null}
                    </div>
                    {!activeJob.terminal ? (
                      <Button
                        variant='destructive'
                        size='sm'
                        disabled={cancelMutation.isPending}
                        onClick={() => cancelMutation.mutate()}
                      >
                        <Square className='size-3.5' />
                        停止任务
                      </Button>
                    ) : null}
                  </div>
                </CardHeader>

                <CardContent className='min-h-0 flex-1 space-y-4 overflow-y-auto pt-4'>
                  {activeJob.status === 'waiting_human' ? (
                    <div className='space-y-2 rounded-lg border border-amber-300 bg-amber-50/60 p-3 dark:border-amber-900 dark:bg-amber-950/30'>
                      <div className='flex items-center gap-1.5 text-sm font-semibold'>
                        <ShieldAlert className='size-4 text-amber-600 dark:text-amber-400' />
                        <span>
                          {activeJob.waiting_kind === 'clarify'
                            ? '当前轮需要你补充澄清'
                            : '当前轮高危步骤需要审批'}
                        </span>
                      </div>
                      {activeJob.waiting_kind === 'clarify' ? (
                        <div className='flex gap-2'>
                          <Input
                            value={clarifyText}
                            onChange={(e) => setClarifyText(e.target.value)}
                            placeholder='输入澄清信息…'
                          />
                          <Button
                            size='sm'
                            disabled={
                              !clarifyText.trim() || answerMutation.isPending
                            }
                            onClick={() => answerMutation.mutate()}
                          >
                            提交并继续
                          </Button>
                        </div>
                      ) : (
                        <div className='flex gap-2'>
                          <Button
                            size='sm'
                            disabled={decideMutation.isPending}
                            onClick={() => decideMutation.mutate('approve')}
                          >
                            批准并继续
                          </Button>
                          <Button
                            size='sm'
                            variant='outline'
                            disabled={decideMutation.isPending}
                            onClick={() => decideMutation.mutate('reject')}
                          >
                            拒绝
                          </Button>
                        </div>
                      )}
                    </div>
                  ) : null}

                  {liveFrames.length > 0 ? (
                    <div className='space-y-1.5 rounded-lg border bg-muted/30 p-3'>
                      <div className='flex items-center gap-1.5 text-xs font-semibold'>
                        <Activity className='size-3.5 text-primary' />
                        <span>SSE 实时事件流</span>
                      </div>
                      <div className='max-h-36 space-y-1 overflow-y-auto font-mono text-[11px]'>
                        {liveFrames.map((f, idx) => (
                          <div
                            key={`${f.seq}-${idx}`}
                            className='flex items-center justify-between text-muted-foreground'
                          >
                            <span>
                              #{f.seq} ·{' '}
                              <span className='text-foreground'>{f.type}</span>
                            </span>
                            <span>{f.at}</span>
                          </div>
                        ))}
                      </div>
                    </div>
                  ) : null}

                  <div className='space-y-3'>
                    <h3 className='text-xs font-semibold tracking-wide text-muted-foreground uppercase'>
                      Epoch 执行与 Checkpoint（{activeJob.epochs.length}）
                    </h3>
                    {activeJob.epochs.length === 0 ? (
                      <p className='text-xs text-muted-foreground'>
                        等待首个 Epoch 启动…
                      </p>
                    ) : (
                      activeJob.epochs.map((ep) => (
                        <Card key={ep.epoch} className='shadow-none'>
                          <CardHeader className='flex-row items-center justify-between border-b py-2.5'>
                            <div className='flex items-center gap-2'>
                              <Badge variant='secondary'>
                                第 {ep.epoch} 轮
                              </Badge>
                              {ep.decision ? (
                                <Badge variant='outline'>
                                  {ep.decision === 'done'
                                    ? '完成'
                                    : ep.decision === 'continue'
                                      ? '继续'
                                      : ep.decision === 'blocked'
                                        ? '受阻'
                                        : ep.decision}
                                </Badge>
                              ) : null}
                            </div>
                            <Button
                              size='sm'
                              variant='ghost'
                              className='h-7 px-2 text-xs'
                              asChild
                            >
                              <Link
                                to='/runs/$runId'
                                params={{ runId: ep.epoch_run_id }}
                              >
                                {devMode ? ep.epoch_run_id : '查看本轮详情'}
                                <ArrowUpRight className='size-3.5' />
                              </Link>
                            </Button>
                          </CardHeader>
                          <CardContent className='space-y-2 pt-3 text-xs'>
                            {ep.checkpoint?.summary?.conclusion ? (
                              <p className='leading-5'>
                                {ep.checkpoint.summary.conclusion}
                              </p>
                            ) : null}
                            {ep.reason ? (
                              <p className='text-muted-foreground'>
                                决策理由：{ep.reason}
                              </p>
                            ) : null}
                            {ep.checkpoint?.steps?.length ? (
                              <div className='space-y-1'>
                                {ep.checkpoint.steps.map((st) => (
                                  <div
                                    key={st.id}
                                    className='flex items-center justify-between gap-2 rounded border px-2 py-1'
                                  >
                                    <span className='truncate font-mono'>
                                      {st.tool || st.capability || st.id}
                                    </span>
                                    <StatusBadge status={st.status} />
                                  </div>
                                ))}
                              </div>
                            ) : null}
                          </CardContent>
                        </Card>
                      ))
                    )}
                  </div>

                  {activeJob.rollups.length > 0 ? (
                    <details className='rounded-lg border p-3 text-xs'>
                      <summary className='cursor-pointer font-medium'>
                        长任务记忆压缩 Rollup（{activeJob.rollups.length}）
                      </summary>
                      <pre className='mt-2 max-h-48 overflow-auto font-mono text-[11px] whitespace-pre-wrap'>
                        {JSON.stringify(activeJob.rollups, null, 2)}
                      </pre>
                    </details>
                  ) : null}
                  <DebugInfoBox
                    items={[
                      { label: '任务 ID (job_id)', value: activeJob.job_id },
                      { label: '工作区路径', value: activeJob.workspace_rel },
                    ]}
                  />
                </CardContent>
              </>
            )}
          </Card>
        </div>
      </Main>
    </>
  )
}
