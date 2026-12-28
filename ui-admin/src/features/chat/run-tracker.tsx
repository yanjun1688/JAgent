import { useMemo, useState } from 'react'
import { Link } from '@tanstack/react-router'
import { useQuery } from '@tanstack/react-query'
import { ArrowUpRight, ChevronDown, ChevronRight, FileText } from 'lucide-react'
import {
  api,
  type ConsoleView,
  type JobView,
  type RequestEvent,
  type RunView,
} from '@/lib/jagent'
import { statusLabel } from '@/lib/format'
import { useDeveloperMode } from '@/context/developer-mode-context'
import { DebugInfoBox } from '@/components/debug-info-box'
import { StatusBadge } from '@/components/status-badge'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card'

function stepObservationsMap(
  events: RequestEvent[]
): Record<string, Record<string, unknown>> {
  const out: Record<string, Record<string, unknown>> = {}
  for (const ev of events) {
    if (ev.type === 'step.finished' && ev.step_id) {
      const obs = ev.payload?.observations
      if (obs && typeof obs === 'object') {
        out[ev.step_id] = obs as Record<string, unknown>
      }
    }
  }
  return out
}

function SubagentJournal({
  runId,
  artifactId,
}: {
  runId: string
  artifactId: string
}) {
  const [open, setOpen] = useState(false)
  const journalQuery = useQuery({
    queryKey: ['artifact-journal', runId, artifactId],
    queryFn: () => api.requestArtifactText(runId, artifactId),
    enabled: open,
    retry: false,
  })

  const entries = useMemo(() => {
    if (!journalQuery.data) return []
    return journalQuery.data
      .split('\n')
      .filter((line) => line.trim())
      .map((line) => {
        try {
          return JSON.parse(line) as Record<string, unknown>
        } catch {
          return { kind: 'raw', text: line }
        }
      })
  }, [journalQuery.data])

  return (
    <div className='space-y-1.5 pt-1'>
      <Button
        type='button'
        variant='outline'
        size='sm'
        className='h-6 px-2 text-[11px]'
        onClick={() => setOpen((v) => !v)}
      >
        <FileText className='size-3' />
        {open ? '收起子代理轨迹' : '查看子代理轨迹'}
      </Button>
      {open ? (
        journalQuery.isPending ? (
          <p className='text-[11px] text-muted-foreground'>加载轨迹中…</p>
        ) : journalQuery.error ? (
          <p className='text-[11px] text-destructive'>
            {String(journalQuery.error)}
          </p>
        ) : (
          <div className='max-h-48 space-y-1 overflow-y-auto rounded border bg-background p-2 font-mono text-[11px]'>
            {entries.map((entry, idx) => (
              <div key={idx} className='border-b pb-1 last:border-b-0 last:pb-0'>
                <span className='font-semibold text-primary'>
                  {String(entry.kind ?? 'entry')}
                </span>
                {entry.tool ? ` · ${String(entry.tool)}` : ''}
                {entry.script_path ? ` · ${String(entry.script_path)}` : ''}
                {typeof entry.exit_code === 'number'
                  ? ` (exit=${entry.exit_code})`
                  : ''}
                {entry.stdout ? (
                  <pre className='mt-0.5 max-h-20 overflow-auto whitespace-pre-wrap text-[10px] text-muted-foreground'>
                    {String(entry.stdout)}
                  </pre>
                ) : null}
                {entry.stderr ? (
                  <pre className='mt-0.5 max-h-20 overflow-auto whitespace-pre-wrap text-[10px] text-destructive'>
                    {String(entry.stderr)}
                  </pre>
                ) : null}
              </div>
            ))}
          </div>
        )
      ) : null}
    </div>
  )
}

function StepDetail({
  runId,
  obs,
}: {
  runId: string
  obs?: Record<string, unknown>
}) {
  if (!obs) {
    return (
      <p className='text-[11px] text-muted-foreground'>暂无步骤观测详情。</p>
    )
  }
  const metrics = obs.metrics as Record<string, unknown> | undefined
  const gaps = Array.isArray(obs.gaps) ? obs.gaps : []
  const journalId =
    typeof obs.journal_artifact_id === 'string' ? obs.journal_artifact_id : ''
  const preview = obs.data ?? obs.answer ?? obs.content ?? obs

  return (
    <div className='space-y-1.5 border-t bg-muted/30 px-2.5 py-2 text-[11px]'>
      {metrics ? (
        <div className='flex flex-wrap gap-2 text-muted-foreground'>
          {typeof metrics.turns === 'number' ? (
            <span>轮次: {metrics.turns}</span>
          ) : null}
          {typeof metrics.iterations === 'number' ? (
            <span>探索轮次: {metrics.iterations}</span>
          ) : null}
          {typeof metrics.execs === 'number' ? (
            <span>执行: {metrics.execs}</span>
          ) : null}
          {typeof metrics.tool_calls === 'number' ? (
            <span>调用: {metrics.tool_calls}</span>
          ) : null}
          {typeof metrics.tokens_in === 'number' ? (
            <span>
              Token: {metrics.tokens_in}/{String(metrics.tokens_out ?? 0)}
            </span>
          ) : null}
        </div>
      ) : null}

      {gaps.length > 0 ? (
        <p className='text-amber-600 dark:text-amber-400'>
          缺口：{gaps.map(String).join('；')}
        </p>
      ) : null}

      <pre className='max-h-36 overflow-auto rounded bg-background p-1.5 font-mono text-[10px] whitespace-pre-wrap'>
        {typeof preview === 'string'
          ? preview
          : JSON.stringify(preview, null, 2)}
      </pre>

      {journalId ? (
        <SubagentJournal runId={runId} artifactId={journalId} />
      ) : null}
    </div>
  )
}

export function RunTracker({
  runId,
  runData,
  consoleData,
  activeJob,
  onSelectEpochRun,
}: {
  runId: string
  runData?: RunView
  consoleData?: ConsoleView
  activeJob?: JobView
  onSelectEpochRun?: (runId: string) => void
}) {
  const { devMode } = useDeveloperMode()
  const [expandedStep, setExpandedStep] = useState<string | null>(null)

  const eventsQuery = useQuery({
    queryKey: ['chat-events', runId],
    queryFn: () => api.requestEvents(runId),
    enabled: Boolean(runId),
    retry: false,
    refetchInterval: (query) => {
      if (query.state.status === 'error') return false
      const st = runData?.status ?? consoleData?.loop.status
      return st === 'running' || st === 'waiting_human' || !st ? 2500 : false
    },
  })

  const obsByStep = useMemo(
    () => stepObservationsMap(eventsQuery.data?.events ?? []),
    [eventsQuery.data]
  )

  const phases = consoleData?.loop.phases ?? []
  const consoleSteps = consoleData?.steps ?? []
  const steps = runData?.steps ?? []
  const revisions = consoleData?.control?.revisions ?? []
  const planAttempts = consoleData?.control?.plan_attempts ?? []
  const cost = consoleData?.cost

  return (
    <aside className='hidden min-h-0 overflow-y-auto lg:block'>
      <Card>
        <CardHeader className='border-b py-3'>
          <div className='flex items-center justify-between gap-2'>
            <CardTitle className='text-sm font-semibold'>执行追踪</CardTitle>
            {revisions.length > 0 ? (
              <Badge variant='secondary' className='text-[10px]'>
                计划 v{1 + revisions.length} · 已重规划
              </Badge>
            ) : planAttempts.length > 0 ? (
              <Badge variant='outline' className='text-[10px]'>
                计划 v1
              </Badge>
            ) : null}
          </div>
        </CardHeader>
        <CardContent className='space-y-4 pt-4 text-sm'>
          {activeJob ? (
            <div className='space-y-2 rounded-lg border bg-muted/20 p-2.5'>
              <div className='flex items-center justify-between gap-2'>
                <span className='text-xs font-semibold'>
                  多轮任务 · Epoch {activeJob.epochs_used}/{activeJob.max_epochs}
                </span>
                <StatusBadge status={activeJob.status} />
              </div>
              {activeJob.epochs.length > 0 ? (
                <div className='flex flex-wrap gap-1'>
                  {activeJob.epochs.map((ep) => {
                    const selected = ep.epoch_run_id === runId
                    const decisionZh =
                      ep.decision === 'done'
                        ? '完成'
                        : ep.decision === 'continue'
                          ? '继续'
                          : ep.decision === 'blocked'
                            ? '受阻'
                            : ep.decision || ''
                    return (
                      <Button
                        key={ep.epoch}
                        type='button'
                        size='sm'
                        variant={selected ? 'default' : 'outline'}
                        className='h-6 px-2 text-[11px]'
                        onClick={() => onSelectEpochRun?.(ep.epoch_run_id)}
                      >
                        {devMode
                          ? `E${ep.epoch}${ep.decision ? `·${ep.decision}` : ''}`
                          : `第 ${ep.epoch} 轮${decisionZh ? `·${decisionZh}` : ''}`}
                      </Button>
                    )
                  })}
                </div>
              ) : null}
            </div>
          ) : null}

          {!runId ? (
            <p className='text-xs text-muted-foreground'>
              发送指令后，这里会实时展示 P → E → S 阶段状态、步骤输出与子代理轨迹。
            </p>
          ) : (
            <>
              <div className='flex items-center justify-between gap-2'>
                <span className='truncate text-xs text-muted-foreground'>
                  {devMode ? (
                    <span className='font-mono'>{runId}</span>
                  ) : (
                    '当前执行状态'
                  )}
                </span>
                {runData ? (
                  <StatusBadge status={runData.status} />
                ) : (
                  <Badge variant='outline'>{statusLabel('running')}</Badge>
                )}
              </div>

              {cost || consoleData?.loop.duration_s ? (
                <div className='flex flex-wrap gap-x-3 gap-y-1 rounded-md bg-muted/40 px-2.5 py-1.5 text-[11px] text-muted-foreground'>
                  {consoleData?.loop.duration_s ? (
                    <span>耗时 {consoleData.loop.duration_s.toFixed(1)}s</span>
                  ) : null}
                  {cost ? (
                    <span>
                      Token {cost.tokens_in}/{cost.tokens_out}
                    </span>
                  ) : null}
                  {cost?.calls ? <span>LLM {cost.calls} 次</span> : null}
                </div>
              ) : null}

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
                    执行步骤（点击展开，共 {consoleSteps.length} 步）
                  </p>
                  <div className='space-y-1.5'>
                    {consoleSteps.map((step, idx) => {
                      const isOpen = expandedStep === step.id
                      return (
                        <div
                          key={step.id}
                          className='overflow-hidden rounded-md border'
                        >
                          <button
                            type='button'
                            onClick={() =>
                              setExpandedStep(isOpen ? null : step.id)
                            }
                            className='flex w-full items-center justify-between gap-2 px-2.5 py-1.5 text-left text-xs hover:bg-muted/50'
                          >
                            <div className='flex min-w-0 items-center gap-1.5'>
                              {isOpen ? (
                                <ChevronDown className='size-3.5 shrink-0 text-muted-foreground' />
                              ) : (
                                <ChevronRight className='size-3.5 shrink-0 text-muted-foreground' />
                              )}
                              <div className='min-w-0'>
                                <p className='truncate font-mono font-medium'>
                                  {step.tool || `第 ${idx + 1} 步`}
                                </p>
                                <p className='truncate text-[10px] text-muted-foreground'>
                                  {devMode ? step.id : `第 ${idx + 1} 步`}
                                </p>
                              </div>
                            </div>
                            <StatusBadge status={step.status} />
                          </button>
                          {isOpen ? (
                            <StepDetail runId={runId} obs={obsByStep[step.id]} />
                          ) : null}
                        </div>
                      )
                    })}
                  </div>
                </div>
              ) : steps.length > 0 ? (
                <div className='space-y-1.5'>
                  <p className='text-xs font-medium text-muted-foreground'>
                    执行步骤（{steps.length}）
                  </p>
                  <div className='space-y-1.5'>
                    {steps.map((step, idx) => (
                      <div
                        key={step.id}
                        className='flex items-center justify-between gap-2 rounded-md border px-2.5 py-1.5 text-xs'
                      >
                        <span className='truncate font-mono'>
                          {devMode ? step.id : `第 ${idx + 1} 步`}
                        </span>
                        <StatusBadge status={step.status} />
                      </div>
                    ))}
                  </div>
                </div>
              ) : null}

              <div className='flex flex-wrap gap-2 pt-1'>
                <Button size='sm' variant='outline' asChild>
                  <Link to='/runs/$runId' params={{ runId }}>
                    查看完整详情
                    <ArrowUpRight className='size-4' />
                  </Link>
                </Button>
                <Button size='sm' variant='ghost' asChild>
                  <Link to='/logs'>运行日志</Link>
                </Button>
              </div>
              <DebugInfoBox
                items={[
                  { label: '任务 ID (job_id)', value: activeJob?.job_id },
                  { label: '执行 ID (run_id)', value: runId },
                ]}
              />
            </>
          )}
        </CardContent>
      </Card>
    </aside>
  )
}
