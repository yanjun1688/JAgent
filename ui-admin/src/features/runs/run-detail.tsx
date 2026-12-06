import { useMemo, useState } from 'react'
import { Link } from '@tanstack/react-router'
import { useMutation, useQuery, useQueryClient, type UseQueryResult } from '@tanstack/react-query'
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
import { api, type VerifyView } from '@/lib/jagent'
import { formatDuration, formatTime, isTerminal, statusLabel } from '@/lib/format'
import { AppHeader } from '@/components/layout/app-header'
import { Main } from '@/components/layout/main'
import { StatusBadge } from '@/components/status-badge'
import { VerdictBadge } from '@/components/verdict-badge'
import { VerdictTable } from '@/components/verdict-table'
import { TestReportPanel } from './test-report'
import { AssessmentPanel } from './assessment-panel'
import { outcomeOfStandardVerdict, summarizeRollup } from '@/lib/verdicts'
import { ErrorState } from '@/components/error-state'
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

export function RunDetail({ runId }: { runId: string }) {
  const queryClient = useQueryClient()
  const [approvalOpen, setApprovalOpen] = useState(false)
  const [tab, setTab] = useState('conclusion')

  const consoleQuery = useQuery({
    queryKey: ['console', runId],
    queryFn: () => api.consoleView(runId),
    refetchInterval: (query) => {
      const data = query.state.data
      if (!data) return 1500
      return isTerminal(data.terminal.status) ? false : 2000
    },
  })

  const runQuery = useQuery({
    queryKey: ['run', runId],
    queryFn: () => api.getRun(runId),
    refetchInterval: (query) => {
      const data = query.state.data
      if (!data) return 2000
      return isTerminal(data.status) ? false : 2000
    },
  })

  const verifyQuery = useQuery({
    queryKey: ['verify', runId],
    queryFn: () => api.verifyRun(runId),
    retry: false,
  })

  const standardsQuery = useQuery({
    queryKey: ['run-standards', runId],
    queryFn: () => api.evaluateRunStandards(runId),
    retry: false,
  })

  // 结论读模型：标准求值 + 签发 + 旧 TestRun 的统一出口（就是「结论」页的同一条数据）。
  const verdictsQuery = useQuery({
    queryKey: ['verdicts', 'run', runId],
    queryFn: () => api.verdicts({ runId }),
    retry: false,
  })

  const [exportEnabled, setExportEnabled] = useState(false)
  const exportQuery = useQuery({
    queryKey: ['export', runId],
    queryFn: () => api.runExport(runId),
    enabled: exportEnabled,
    retry: false,
  })

  const decision = useMutation({
    mutationFn: (value: 'approve' | 'reject') => api.decide(runId, value),
    onSuccess: () => {
      toast.success('已提交决定')
      setApprovalOpen(false)
      void queryClient.invalidateQueries({ queryKey: ['run', runId] })
      void queryClient.invalidateQueries({ queryKey: ['console', runId] })
    },
    onError: (error) => toast.error(String(error)),
  })

  const cancel = useMutation({
    mutationFn: () => api.cancel(runId),
    onSuccess: () => {
      toast.success('已请求取消')
      void queryClient.invalidateQueries({ queryKey: ['run', runId] })
      void queryClient.invalidateQueries({ queryKey: ['console', runId] })
    },
    onError: (error) => toast.error(String(error)),
  })

  const view = consoleQuery.data
  const run = runQuery.data
  const status = view?.terminal.status ?? run?.status ?? 'running'
  const terminal = isTerminal(status)
  const contract = view?.steps.filter((step) => step.verification === 'contract').length ?? 0
  const executionOnly =
    view?.steps.filter((step) => step.verification === 'execution_only').length ?? 0
  const notRun = view?.steps.filter((step) => step.verification === 'not_applicable').length ?? 0

  const rows = useMemo(() => (view?.flow.rows ?? []).slice(-120), [view])

  if (consoleQuery.error && runQuery.error) {
    return (
      <>
        <AppHeader />
        <Main>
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
              {view ? <span>时长 {formatDuration(view.loop.duration_s)}</span> : null}
            </div>
          </div>
          <div className='flex flex-wrap gap-2'>
            <Button variant='outline' size='sm' onClick={() => void consoleQuery.refetch()}>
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
                <Link to='/tasks/$sessionId' params={{ sessionId: view.session_id }}>
                  回到任务回答
                </Link>
              </Button>
            </CardContent>
          </Card>
        ) : null}

        <div className='grid gap-3 sm:grid-cols-2 xl:grid-cols-4'>
          <Metric label='事件' value={view?.loop.events ?? '—'} />
          <Metric
            label='已结算'
            value={view ? `${view.loop.settled}/${view.loop.total}` : '—'}
          />
          <Metric label='合同证据' value={contract} />
          <Metric label='仅执行 / 未跑' value={`${executionOnly} / ${notRun}`} />
        </div>

        <Tabs
          value={tab}
          onValueChange={setTab}
          className='flex min-h-0 flex-1 flex-col gap-3'
        >
          <TabsList className='w-fit'>
            <TabsTrigger value='conclusion'>结论</TabsTrigger>
            <TabsTrigger value='evidence'>证据</TabsTrigger>
            <TabsTrigger value='process'>过程</TabsTrigger>
            <TabsTrigger value='standards'>标准</TabsTrigger>
            <TabsTrigger value='export'>导出</TabsTrigger>
          </TabsList>

          <TabsContent value='conclusion' className='space-y-3'>
            <AssessmentPanel runId={runId} />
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
                <CardDescription>{view?.terminal.summary || run?.summary || '—'}</CardDescription>
              </CardHeader>
              <CardContent className='space-y-3'>
                <div className='flex flex-wrap items-center gap-2'>
                  <VerdictBadge outcome={verdictsQuery.data?.rollup.outcome} />
                  <span className='text-xs text-muted-foreground'>
                    {summarizeRollup(verdictsQuery.data?.rollup).detail}
                  </span>
                  <span className='text-xs text-muted-foreground'>
                    · 执行{statusLabel(status)}不等于通过
                  </span>
                </div>
                {verdictsQuery.error ? (
                  <p className='text-xs text-destructive'>{String(verdictsQuery.error)}</p>
                ) : null}
                <p className='text-sm text-muted-foreground'>
                  这里只放结论（过 / 不过 / 判不了）。逐步证据与执行对账在「证据」页，
                  标准求值的原始结果在「标准」页。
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
            {verdictsQuery.data && verdictsQuery.data.items.length > 0 ? (
              <VerdictTable items={verdictsQuery.data.items.slice(0, 20)} compact />
            ) : null}
            {verdictsQuery.data && verdictsQuery.data.items.length > 20 ? (
              <p className='text-xs text-muted-foreground'>
                只显示前 20 条；全部结论在「结论」页。
              </p>
            ) : null}
          </TabsContent>

          <TabsContent value='evidence'>
            <div className='space-y-3'>
              <TestReportPanel runId={runId} />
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
                      </TableRow>
                    </TableHeader>
                    <TableBody>
                      {view.steps.map((step) => (
                        <TableRow key={step.id}>
                          <TableCell className='font-mono text-xs'>{step.id}</TableCell>
                          <TableCell className='text-xs'>
                            {step.tool}
                            {step.arg ? (
                              <span className='text-muted-foreground'> · {step.arg}</span>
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
                <CardDescription>最近 {rows.length} 条；时间线按 seq 升序。</CardDescription>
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
                            <span className='ms-1 text-muted-foreground'>{row.verb}</span>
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

          <TabsContent value='standards'>
            <Card>
              <CardHeader>
                <CardTitle className='text-base'>标准判定</CardTitle>
                <CardDescription>按当前标准库逐条评估这次运行。</CardDescription>
              </CardHeader>
              <CardContent>
                {standardsQuery.isPending ? (
                  <p className='text-sm text-muted-foreground'>评估中…</p>
                ) : standardsQuery.error ? (
                  <ErrorState
                    message={String(standardsQuery.error)}
                    onRetry={() => void standardsQuery.refetch()}
                  />
                ) : standardsQuery.data?.verdicts.length ? (
                  <Table>
                    <TableHeader>
                      <TableRow>
                        <TableHead>标准</TableHead>
                        <TableHead>业务表达</TableHead>
                        <TableHead>判定</TableHead>
                        <TableHead>细节</TableHead>
                      </TableRow>
                    </TableHeader>
                    <TableBody>
                      {standardsQuery.data.verdicts.map((verdict) => (
                        <TableRow key={verdict.standard_id}>
                          <TableCell className='font-mono text-xs'>
                            {verdict.standard_id}
                          </TableCell>
                          <TableCell className='max-w-[320px] truncate text-sm'>
                            {verdict.business || verdict.scene || '—'}
                          </TableCell>
                          <TableCell>
                            {/* 标准库返回 hit/miss/undecidable；这里翻译成三个词，
                                不再用 pass/fail 判断（历史 bug：全部落到"待确认"）。 */}
                            <VerdictBadge outcome={outcomeOfStandardVerdict(verdict.verdict)} />
                          </TableCell>
                          <TableCell className='max-w-[420px] truncate text-xs text-muted-foreground'>
                            {verdict.detail}
                          </TableCell>
                        </TableRow>
                      ))}
                    </TableBody>
                  </Table>
                ) : (
                  <p className='text-sm text-muted-foreground'>没有可评估的标准。</p>
                )}
              </CardContent>
            </Card>
          </TabsContent>

          <TabsContent value='export'>
            <Card>
              <CardHeader>
                <CardTitle className='text-base'>导出</CardTitle>
                <CardDescription>一页结论 + 五段式证据包（Markdown）。</CardDescription>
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
                        onClick={() => download(`${runId}-one-pager.md`, exportQuery.data.one_pager)}
                      >
                        下载一页结论
                      </Button>
                      <Button
                        size='sm'
                        variant='outline'
                        onClick={() =>
                          download(`${runId}-evidence.md`, exportQuery.data.evidence_package)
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
                      <summary className='cursor-pointer text-sm font-medium'>证据包</summary>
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

      <Dialog open={approvalOpen} onOpenChange={setApprovalOpen}>
        <DialogContent className='sm:max-w-xl'>
          <DialogHeader>
            <DialogTitle>这一步需要你确认</DialogTitle>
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
  if (query.isPending) return <p className='text-sm text-muted-foreground'>读取证据中…</p>
  if (query.error) {
    return <ErrorState message={String(query.error)} onRetry={() => void query.refetch()} />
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
          声称 vs 证据
        </CardTitle>
        <CardDescription>
          声称 {view.claimed.verdict}
          {view.claimed.fail_reason ? ` · ${view.claimed.fail_reason}` : ''}
          {view.problems.length ? ` · ${view.problems.join('；')}` : ''}
        </CardDescription>
      </CardHeader>
      <CardContent className='space-y-3'>
        {view.steps.map((step) => (
          <details key={step.step_id} className='rounded-lg border p-3'>
            <summary className='flex cursor-pointer flex-wrap items-center gap-2 text-sm'>
              <span className='font-mono text-xs'>{step.step_id}</span>
              <span className='text-muted-foreground'>{step.tool}</span>
              <StatusBadge status={step.status} />
              <span className='text-xs text-muted-foreground'>{step.verification}</span>
              {step.invalidated ? (
                <span className='text-xs text-amber-600'>已失效</span>
              ) : null}
            </summary>
            <div className='mt-3 grid gap-3 lg:grid-cols-2'>
              <div>
                <p className='mb-1 text-xs font-medium text-muted-foreground'>工具参数</p>
                <pre className='max-h-56 overflow-auto rounded-md bg-muted/40 p-2 text-xs whitespace-pre-wrap'>
                  {JSON.stringify(step.args, null, 2)}
                </pre>
              </div>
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
        ))}
      </CardContent>
    </Card>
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
