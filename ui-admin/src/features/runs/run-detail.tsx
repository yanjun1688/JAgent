import { useMemo, useState } from 'react'
import {
  useMutation,
  useQuery,
  useQueryClient,
  type UseQueryResult,
} from '@tanstack/react-query'
import { Link } from '@tanstack/react-router'
import { ApprovalCountdown } from '@/components/approval-countdown'
import {
  AlertTriangle,
  ArrowLeft,
  CheckCircle2,
  Download,
  ExternalLink,
  RefreshCw,
  XCircle,
} from 'lucide-react'
import { toast } from 'sonner'
import {
  formatDuration,
  formatMillis,
  formatTime,
  isTerminal,
  statusLabel,
} from '@/lib/format'
import {
  api,
  friendlyErrorMessage,
  type RequestEvent,
  type VerifyStep,
  type VerifyView,
} from '@/lib/jagent'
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
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog'
import { Separator } from '@/components/ui/separator'
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from '@/components/ui/table'
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs'
import { ErrorState } from '@/components/error-state'
import { AppHeader } from '@/components/layout/app-header'
import { Main } from '@/components/layout/main'
import { StatusBadge } from '@/components/status-badge'
import { ControlPlane } from './control-plane'

export function RunDetail({ runId }: { runId: string }) {
  const queryClient = useQueryClient()
  const [approvalOpen, setApprovalOpen] = useState(false)
  const [tab, setTab] = useState('conclusion')

  const consoleQuery = useQuery({
    queryKey: ['console', runId],
    queryFn: () => api.consoleView(runId),
    refetchInterval: (query) => {
      if (query.state.status === 'error') return false
      const data = query.state.data
      if (!data) return 1500
      return isTerminal(data.terminal.status) ? false : 2000
    },
  })

  const runQuery = useQuery({
    queryKey: ['run', runId],
    queryFn: () => api.getRun(runId),
    refetchInterval: (query) => {
      if (query.state.status === 'error') return false
      const data = query.state.data
      if (!data) return 2000
      return isTerminal(data.status) ? false : 2000
    },
  })

  const decision = useMutation({
    mutationFn: (value: 'approve' | 'reject') => api.decide(runId, value),
    onMutate: (value) => {
      setApprovalOpen(false)
      toast.info(value === 'approve' ? '已提交决定，正在继续执行…' : '已提交拒绝…')
      window.setTimeout(() => {
        void queryClient.invalidateQueries({ queryKey: ['run', runId] })
        void queryClient.invalidateQueries({ queryKey: ['console', runId] })
      }, 600)
    },
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['run', runId] })
      void queryClient.invalidateQueries({ queryKey: ['console', runId] })
      void queryClient.invalidateQueries({ queryKey: ['verify', runId] })
    },
    onError: (error) => toast.error(friendlyErrorMessage(error)),
  })

  const cancel = useMutation({
    mutationFn: () => api.cancel(runId),
    onSuccess: () => {
      toast.success('已请求取消')
      void queryClient.invalidateQueries({ queryKey: ['run', runId] })
      void queryClient.invalidateQueries({ queryKey: ['console', runId] })
      void queryClient.invalidateQueries({ queryKey: ['verify', runId] })
    },
    onError: (error) => toast.error(friendlyErrorMessage(error)),
  })

  const view = consoleQuery.data
  const run = runQuery.data
  const status = view?.terminal.status ?? run?.status ?? 'running'
  const terminal = isTerminal(status)

  const verifyQuery = useQuery({
    queryKey: ['verify', runId, terminal],
    queryFn: () => api.verifyRun(runId),
    retry: false,
  })
  // 原始事件是只读快照：打开页签时读一次，之后手动刷新。
  // 不自动轮询：一条 plan.frozen 里可能带几十万字符的 capability_snapshot，
  // 每 2 秒重下全部事件没有收益（实时过程看「过程」页）。
  const eventsQuery = useQuery({
    queryKey: ['events', runId],
    queryFn: () => api.requestEvents(runId),
    enabled: tab === 'events',
    retry: false,
  })

  const [exportEnabled, setExportEnabled] = useState(false)
  const exportQuery = useQuery({
    queryKey: ['export', runId],
    queryFn: () => api.runExport(runId),
    enabled: exportEnabled,
    retry: false,
  })

  const contract =
    view?.steps.filter((step) => step.verification === 'contract').length ?? 0
  const executionOnly =
    view?.steps.filter((step) => step.verification === 'execution_only')
      .length ?? 0
  const notRun =
    view?.steps.filter((step) => step.verification === 'not_applicable')
      .length ?? 0

  const rows = useMemo(() => (view?.flow.rows ?? []).slice(-120), [view])

  if (consoleQuery.error && runQuery.error) {
    return (
      <>
        <AppHeader />
        <Main fluid>
          <ErrorState
            message={String(consoleQuery.error ?? runQuery.error)}
            onRetry={() => {
              void consoleQuery.refetch()
              void runQuery.refetch()
            }}
          />
        </Main>
      </>
    )
  }

  return (
    <>
      <AppHeader />
      <Main fluid className='flex flex-1 flex-col gap-5'>
        <Button variant='ghost' size='sm' className='w-fit' asChild>
          <Link to='/runs'>
            <ArrowLeft className='size-4' />
            运行
          </Link>
        </Button>

        <div className='flex flex-wrap items-start justify-between gap-3'>
          <div className='min-w-0 space-y-2'>
            <div className='flex flex-wrap items-center gap-2'>
              <h1 className='font-mono text-xl font-bold'>{runId}</h1>
              <StatusBadge status={status} />
            </div>
            <p className='max-w-3xl text-sm text-muted-foreground'>
              {view?.goal || run?.summary || '读取运行中…'}
            </p>
            <div className='flex flex-wrap gap-3 text-xs text-muted-foreground'>
              {view?.session_id ? (
                <Link
                  to='/tasks/$sessionId'
                  params={{ sessionId: view.session_id }}
                  className='underline underline-offset-4'
                >
                  所属任务 {view.session_id}
                </Link>
              ) : null}
              {view ? <span>开始 {formatTime(view.started_at)}</span> : null}
              {view ? (
                <span>时长 {formatDuration(view.loop.duration_s)}</span>
              ) : null}
            </div>
          </div>
          <div className='flex flex-wrap gap-2'>
            <Button
              variant='outline'
              size='sm'
              onClick={() => {
                void consoleQuery.refetch()
                void runQuery.refetch()
                void verifyQuery.refetch()
              }}
            >
              <RefreshCw className='size-4' />
              刷新
            </Button>
            {!terminal ? (
              <Button
                variant='outline'
                size='sm'
                onClick={() => cancel.mutate()}
                disabled={cancel.isPending}
              >
                取消
              </Button>
            ) : null}
            <Button
              variant='outline'
              size='sm'
              onClick={() => {
                setExportEnabled(true)
                setTab('export')
              }}
            >
              <Download className='size-4' />
              导出
            </Button>
          </div>
        </div>

        {run?.approval ? (
          <Card className='border-amber-300 bg-amber-50/60 dark:border-amber-900 dark:bg-amber-950/30'>
            <CardHeader className='pb-2'>
              <CardTitle className='flex items-center gap-2 text-base'>
                <AlertTriangle className='size-4 text-amber-600' />
                需要你确认这一步
              </CardTitle>
              <CardDescription>批准后运行时才会继续。</CardDescription>
            </CardHeader>
            <CardContent className='flex flex-wrap items-center gap-3'>
              <pre className='min-w-0 flex-1 overflow-x-auto rounded-md bg-background/70 px-3 py-2 font-mono text-xs'>
                {run.approval.what}
              </pre>
              <Button size='sm' onClick={() => setApprovalOpen(true)}>
                查看并确认
              </Button>
            </CardContent>
          </Card>
        ) : null}

        {run?.question && !run.approval && view?.session_id ? (
          <Card className='border-amber-300 bg-amber-50/60 dark:border-amber-900 dark:bg-amber-950/30'>
            <CardContent className='flex items-center gap-2 py-3 text-sm'>
              <AlertTriangle className='size-4 text-amber-600' />
              运行时在等一个回答：
              <span className='font-medium'>{run.question.text}</span>
              <Button variant='link' size='sm' asChild>
                <Link
                  to='/tasks/$sessionId'
                  params={{ sessionId: view.session_id }}
                >
                  回到任务回答
                </Link>
              </Button>
            </CardContent>
          </Card>
        ) : null}

        <div className='grid gap-3 sm:grid-cols-2 xl:grid-cols-6'>
          <Metric label='事件' value={view?.loop.events ?? '—'} />
          <Metric
            label='已结算'
            value={view ? `${view.loop.settled}/${view.loop.total}` : '—'}
          />
          <Metric label='合同证据' value={contract} />
          <Metric
            label='仅执行 / 未跑'
            value={`${executionOnly} / ${notRun}`}
          />
          <Metric
            label='Token（入 / 出）'
            value={
              view?.cost
                ? `${view.cost.tokens_in} / ${view.cost.tokens_out}`
                : '—'
            }
          />
          <Metric
            label='预算（步数 / 墙钟）'
            value={
              view?.cost
                ? `${Math.round(view.cost.budget.steps ?? 0)} / ${Math.round(
                    view.cost.budget.wall_s ?? 0
                  )}s`
                : '—'
            }
          />
        </div>

        <ControlPlane control={view?.control} runId={runId} />

        <Tabs
          value={tab}
          onValueChange={setTab}
          className='flex min-h-0 flex-1 flex-col gap-3'
        >
          <TabsList className='w-fit'>
            <TabsTrigger value='conclusion'>结论</TabsTrigger>
            <TabsTrigger value='evidence'>证据</TabsTrigger>
            <TabsTrigger value='process'>过程</TabsTrigger>
            <TabsTrigger value='events'>事件</TabsTrigger>
            <TabsTrigger value='export'>导出</TabsTrigger>
          </TabsList>

          <TabsContent value='conclusion' className='space-y-3'>
            <Card>
              <CardHeader>
                <CardTitle className='flex items-center gap-2'>
                  {status === 'failed' ? (
                    <XCircle className='size-5 text-destructive' />
                  ) : status === 'completed' ? (
                    <CheckCircle2 className='size-5 text-emerald-600' />
                  ) : null}
                  {statusLabel(status)}
                </CardTitle>
                <CardDescription>
                  {view?.terminal.summary || run?.summary || '—'}
                </CardDescription>
              </CardHeader>
              <CardContent className='space-y-3'>
                <p className='text-sm text-muted-foreground'>
                  这里只放执行结论与证据入口。执行完成只表示跑完了，不等于做对了；
                  逐步证据在「证据」页，完整导出在「导出」页。
                </p>
                <div className='flex flex-wrap gap-2'>
                  <Button
                    size='sm'
                    variant='outline'
                    onClick={() => {
                      setExportEnabled(true)
                      setTab('export')
                    }}
                  >
                    <ExternalLink className='size-4' />
                    完整导出
                  </Button>
                  {!terminal ? (
                    <Button
                      size='sm'
                      variant='outline'
                      onClick={() => cancel.mutate()}
                      disabled={cancel.isPending}
                    >
                      取消运行
                    </Button>
                  ) : null}
                </div>
              </CardContent>
            </Card>
          </TabsContent>

          <TabsContent value='evidence'>
            <div className='space-y-3'>
              <EvidencePanel query={verifyQuery} />
            </div>
          </TabsContent>

          <TabsContent value='process' className='space-y-4'>
            <Card>
              <CardHeader>
                <CardTitle className='text-base'>步骤</CardTitle>
                <CardDescription>计划顺序；工具 + 主参数。</CardDescription>
              </CardHeader>
              <CardContent>
                {view?.steps.length ? (
                  <Table>
                    <TableHeader>
                      <TableRow>
                        <TableHead>步骤</TableHead>
                        <TableHead>工具</TableHead>
                        <TableHead>状态</TableHead>
                        <TableHead>验证</TableHead>
                        <TableHead className='text-right'>尝试</TableHead>
                        <TableHead className='text-right'>耗时</TableHead>
                      </TableRow>
                    </TableHeader>
                    <TableBody>
                      {view.steps.map((step) => (
                        <TableRow key={step.id}>
                          <TableCell className='font-mono text-xs'>
                            {step.id}
                          </TableCell>
                          <TableCell className='text-xs'>
                            {step.tool}
                            {step.arg ? (
                              <span className='text-muted-foreground'>
                                {' '}
                                · {step.arg}
                              </span>
                            ) : null}
                          </TableCell>
                          <TableCell>
                            <StatusBadge status={step.status} />
                          </TableCell>
                          <TableCell className='text-xs text-muted-foreground'>
                            {step.verification}
                          </TableCell>
                          <TableCell className='text-right font-mono text-xs'>
                            {step.attempts}
                          </TableCell>
                          <TableCell className='text-right font-mono text-xs'>
                            {formatMillis(step.duration_ms)}
                          </TableCell>
                        </TableRow>
                      ))}
                    </TableBody>
                  </Table>
                ) : (
                  <p className='text-sm text-muted-foreground'>还没有步骤。</p>
                )}
              </CardContent>
            </Card>

            <Card>
              <CardHeader>
                <CardTitle className='text-base'>事件</CardTitle>
                <CardDescription>
                  最近 {rows.length} 条；时间线按 seq 升序。
                </CardDescription>
              </CardHeader>
              <CardContent>
                <div className='max-h-[520px] overflow-y-auto'>
                  <Table>
                    <TableHeader>
                      <TableRow>
                        <TableHead className='w-20'>seq</TableHead>
                        <TableHead className='w-24'>时间</TableHead>
                        <TableHead>路由</TableHead>
                        <TableHead>摘要</TableHead>
                        <TableHead className='text-right'>间隔</TableHead>
                      </TableRow>
                    </TableHeader>
                    <TableBody>
                      {rows.map((row) => (
                        <TableRow key={row.seq}>
                          <TableCell className='font-mono text-xs text-muted-foreground'>
                            {row.seq}
                          </TableCell>
                          <TableCell className='font-mono text-xs text-muted-foreground'>
                            {formatTime(row.at)}
                          </TableCell>
                          <TableCell className='text-xs'>
                            {row.src} → {row.dst}
                            <span className='ms-1 text-muted-foreground'>
                              {row.verb}
                            </span>
                          </TableCell>
                          <TableCell className='max-w-[520px] truncate text-xs'>
                            {row.brief}
                          </TableCell>
                          <TableCell className='text-right font-mono text-xs text-muted-foreground'>
                            {row.delta_ms === null ? '—' : `${row.delta_ms}ms`}
                          </TableCell>
                        </TableRow>
                      ))}
                    </TableBody>
                  </Table>
                </div>
              </CardContent>
            </Card>
          </TabsContent>

          <TabsContent value='events' className='space-y-4'>
            <Card>
              <CardHeader>
                <div className='flex flex-wrap items-start justify-between gap-3'>
                  <div>
                    <CardTitle className='text-base'>原始事件</CardTitle>
                    <CardDescription>
                      事件库是唯一真相，这里原样列出、不做折叠；点开一行才解析
                      payload（快照里可能带很大的 capability_snapshot）。
                    </CardDescription>
                  </div>
                  <Button
                    variant='outline'
                    size='sm'
                    onClick={() => void eventsQuery.refetch()}
                    disabled={eventsQuery.isFetching}
                  >
                    <RefreshCw className='size-4' />
                    刷新事件
                  </Button>
                </div>
              </CardHeader>
              <CardContent>
                {eventsQuery.error ? (
                  <ErrorState
                    message={String(eventsQuery.error)}
                    onRetry={() => void eventsQuery.refetch()}
                  />
                ) : eventsQuery.isPending ? (
                  <p className='text-sm text-muted-foreground'>读取事件中…</p>
                ) : !eventsQuery.data?.events.length ? (
                  <p className='text-sm text-muted-foreground'>还没有事件。</p>
                ) : (
                  <div className='max-h-[560px] space-y-1 overflow-y-auto'>
                    <p className='pb-1 text-xs text-muted-foreground'>
                      共 {eventsQuery.data.events.length}{' '}
                      条（快照，运行中要看实时过程请切「过程」）
                    </p>
                    {eventsQuery.data.events.map((event) => (
                      <EventRow key={event.seq} event={event} />
                    ))}
                  </div>
                )}
              </CardContent>
            </Card>
          </TabsContent>

          <TabsContent value='export'>
            <Card>
              <CardHeader>
                <CardTitle className='text-base'>导出</CardTitle>
                <CardDescription>
                  一页结论 + 证据清单（Markdown：结论 / 理由 / 事实 / 事件）。
                </CardDescription>
              </CardHeader>
              <CardContent className='space-y-3'>
                {!exportEnabled ? (
                  <Button size='sm' onClick={() => setExportEnabled(true)}>
                    <Download className='size-4' />
                    生成导出
                  </Button>
                ) : exportQuery.isPending ? (
                  <p className='text-sm text-muted-foreground'>生成中…</p>
                ) : exportQuery.error ? (
                  <ErrorState
                    message={String(exportQuery.error)}
                    onRetry={() => void exportQuery.refetch()}
                  />
                ) : exportQuery.data ? (
                  <>
                    <div className='flex gap-2'>
                      <Button
                        size='sm'
                        variant='outline'
                        onClick={() =>
                          download(
                            `${runId}-one-pager.md`,
                            exportQuery.data.one_pager
                          )
                        }
                      >
                        下载一页结论
                      </Button>
                      <Button
                        size='sm'
                        variant='outline'
                        onClick={() =>
                          download(
                            `${runId}-evidence.md`,
                            exportQuery.data.evidence_package
                          )
                        }
                      >
                        下载证据包
                      </Button>
                    </div>
                    <Separator />
                    <pre className='max-h-[520px] overflow-auto rounded-md border bg-muted/30 p-3 text-xs whitespace-pre-wrap'>
                      {exportQuery.data.one_pager}
                    </pre>
                    <details className='rounded-md border p-3'>
                      <summary className='cursor-pointer text-sm font-medium'>
                        证据包
                      </summary>
                      <pre className='mt-2 max-h-[420px] overflow-auto text-xs whitespace-pre-wrap'>
                        {exportQuery.data.evidence_package}
                      </pre>
                    </details>
                  </>
                ) : null}
              </CardContent>
            </Card>
          </TabsContent>
        </Tabs>
      </Main>

      <Dialog open={approvalOpen && Boolean(run?.approval)} onOpenChange={setApprovalOpen}>
        <DialogContent className='sm:max-w-xl'>
          <DialogHeader>
            <DialogTitle className='flex items-center justify-between gap-2 pr-6'>
              <span>这一步需要你确认</span>
              <ApprovalCountdown
                expiresAt={run?.approval?.expires_at}
                onExpire={() => {
                  setApprovalOpen(false)
                  void queryClient.invalidateQueries({ queryKey: ['run', runId] })
                  void queryClient.invalidateQueries({ queryKey: ['console', runId] })
                }}
              />
            </DialogTitle>
            <DialogDescription>
              批准后运行时才会继续。请确认命令与参数就是你要执行的。
            </DialogDescription>
          </DialogHeader>
          <pre className='max-h-64 overflow-auto rounded-md border bg-muted/40 p-3 font-mono text-xs whitespace-pre-wrap'>
            {run?.approval?.what ?? ''}
          </pre>
          <DialogFooter>
            <Button
              variant='outline'
              onClick={() => decision.mutate('reject')}
              disabled={decision.isPending}
            >
              拒绝
            </Button>
            <Button
              onClick={() => decision.mutate('approve')}
              disabled={decision.isPending}
            >
              {decision.isPending ? '提交中…' : '批准并继续'}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </>
  )
}

function Metric({ label, value }: { label: string; value: string | number }) {
  return (
    <Card>
      <CardContent className='py-3'>
        <p className='text-xs text-muted-foreground'>{label}</p>
        <p className='mt-0.5 font-mono text-lg font-semibold'>{value}</p>
      </CardContent>
    </Card>
  )
}

function EvidencePanel({ query }: { query: UseQueryResult<VerifyView> }) {
  if (query.isPending)
    return <p className='text-sm text-muted-foreground'>读取证据中…</p>
  if (query.error) {
    return (
      <ErrorState
        message={String(query.error)}
        onRetry={() => void query.refetch()}
      />
    )
  }
  const view = query.data
  if (!view) return null

  return (
    <Card>
      <CardHeader>
        <CardTitle className='flex items-center gap-2 text-base'>
          {view.consistent ? (
            <CheckCircle2 className='size-4 text-emerald-600' />
          ) : (
            <AlertTriangle className='size-4 text-destructive' />
          )}
          结论与来源
        </CardTitle>
        <CardDescription>
          声称 {view.claimed.verdict}
          {view.claimed.fail_reason ? ` · ${view.claimed.fail_reason}` : ''}
          {view.problems.length ? ` · ${view.problems.join('；')}` : ''}
        </CardDescription>
      </CardHeader>
      <CardContent className='space-y-3'>
        {view.steps.map((step) => (
          <StepEvidence key={step.step_id} step={step} />
        ))}
      </CardContent>
    </Card>
  )
}

/** 一行原始事件：payload 只在展开时序列化，列表渲染不做无谓的 JSON 格式化。 */
function EventRow({ event }: { event: RequestEvent }) {
  const [open, setOpen] = useState(false)
  return (
    <details
      className='rounded-md border px-2 py-1.5'
      onToggle={(toggleEvent) => setOpen(toggleEvent.currentTarget.open)}
    >
      <summary className='flex cursor-pointer flex-wrap items-center gap-2 text-xs'>
        <span className='font-mono text-muted-foreground'>#{event.seq}</span>
        <span className='font-mono'>{event.type}</span>
        {event.stage ? (
          <span className='text-muted-foreground'>{event.stage}</span>
        ) : null}
        {event.step_id ? (
          <span className='font-mono text-muted-foreground'>
            {event.step_id}
          </span>
        ) : null}
        <span className='ms-auto text-muted-foreground'>
          {formatTime(event.at)}
        </span>
      </summary>
      {open ? (
        <pre className='mt-2 max-h-64 overflow-auto text-xs whitespace-pre-wrap'>
          {JSON.stringify(event.payload, null, 2)}
        </pre>
      ) : null}
    </details>
  )
}

/** 一步的证据：参数（有才显示）、观测、检查项（有才显示）。 */
function StepEvidence({ step }: { step: VerifyStep }) {
  const hasArgs = Object.keys(step.args ?? {}).length > 0
  return (
    <details className='rounded-lg border p-3'>
      <summary className='flex cursor-pointer flex-wrap items-center gap-2 text-sm'>
        <span className='font-mono text-xs'>{step.step_id}</span>
        <span className='text-muted-foreground'>{step.tool}</span>
        <StatusBadge status={step.status} />
        <span className='text-xs text-muted-foreground'>
          {step.verification}
        </span>
      </summary>
      <div className={hasArgs ? 'mt-3 grid gap-3 lg:grid-cols-2' : 'mt-3'}>
        {hasArgs ? (
          <div>
            <p className='mb-1 text-xs font-medium text-muted-foreground'>
              工具参数
            </p>
            <pre className='max-h-56 overflow-auto rounded-md bg-muted/40 p-2 text-xs whitespace-pre-wrap'>
              {JSON.stringify(step.args, null, 2)}
            </pre>
          </div>
        ) : null}
        <div>
          <p className='mb-1 text-xs font-medium text-muted-foreground'>观测</p>
          <pre className='max-h-56 overflow-auto rounded-md bg-muted/40 p-2 text-xs whitespace-pre-wrap'>
            {JSON.stringify(step.observations, null, 2)}
          </pre>
        </div>
      </div>
      {step.checks.length ? (
        <div className='mt-3'>
          <p className='mb-1 text-xs font-medium text-muted-foreground'>检查</p>
          <ul className='space-y-1 text-xs'>
            {step.checks.map((check, index) => (
              <li key={index} className='text-muted-foreground'>
                {JSON.stringify(check)}
              </li>
            ))}
          </ul>
        </div>
      ) : null}
    </details>
  )
}

function download(name: string, content: string) {
  const blob = new Blob([content], { type: 'text/markdown;charset=utf-8' })
  const url = URL.createObjectURL(blob)
  const link = document.createElement('a')
  link.href = url
  link.download = name
  link.click()
  URL.revokeObjectURL(url)
}
