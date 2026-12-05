import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Activity, Sparkles, Wand2 } from 'lucide-react'
import { toast } from 'sonner'
import { api, type AiAnalysis, type TestPlan, type TestRun } from '@/lib/jagent'
import { AppHeader } from '@/components/layout/app-header'
import { Main } from '@/components/layout/main'
import { PageHeader } from '@/components/page-header'
import { EmptyState } from '@/components/empty-state'
import { ErrorState } from '@/components/error-state'
import { StatusBadge } from '@/components/status-badge'
import { Button } from '@/components/ui/button'
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog'
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from '@/components/ui/table'

export function TestRuns() {
  const queryClient = useQueryClient()
  const query = useQuery({ queryKey: ['test-runs'], queryFn: () => api.listTestRuns() })
  const [selected, setSelected] = useState<TestRun | null>(null)
  const [analysis, setAnalysis] = useState<AiAnalysis | null>(null)
  const [repairPlan, setRepairPlan] = useState<TestPlan | null>(null)
  const [repairWarnings, setRepairWarnings] = useState<string[]>([])
  const rows = query.data?.test_runs ?? []

  const explain = useMutation({
    mutationFn: (runId: string) => api.explainTestRun(runId),
    onSuccess: (result) => {
      setAnalysis(result.explanation.analysis)
      setRepairPlan(null)
      setRepairWarnings([])
    },
    onError: (error) => toast.error(errorText(error)),
  })

  const repair = useMutation({
    mutationFn: (runId: string) => api.repairTestRun(runId),
    onSuccess: (result) => {
      setAnalysis(result.repair.analysis)
      setRepairPlan(result.repair.plan)
      setRepairWarnings(result.repair.warnings)
    },
    onError: (error) => toast.error(errorText(error)),
  })

  const saveRepair = useMutation({
    mutationFn: (plan: TestPlan) => api.createPlan(plan.spec_id, plan),
    onSuccess: () => {
      toast.success('修复草案已保存为新的测试计划 draft')
      void queryClient.invalidateQueries({ queryKey: ['test-plans'] })
    },
    onError: (error) => toast.error(errorText(error)),
  })

  function openRun(run: TestRun) {
    setSelected(run)
    setAnalysis(null)
    setRepairPlan(null)
    setRepairWarnings([])
  }

  return (
    <>
      <AppHeader />
      <Main fluid className='flex flex-1 flex-col gap-6'>
        <PageHeader
          title='测试结果'
          description='TestRun 是确定性执行结果；run.completed 只表示执行完成，两者不混淆。'
        />
        {query.error ? (
          <ErrorState message={String(query.error)} onRetry={() => void query.refetch()} />
        ) : query.isPending ? (
          <p className='text-sm text-muted-foreground'>读取中…</p>
        ) : rows.length === 0 ? (
          <EmptyState
            title='还没有测试结果'
            description='批准并运行一个测试计划后，结果会出现在这里。'
            icon={Activity}
          />
        ) : (
          <div className='overflow-hidden rounded-xl border'>
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>TestRun</TableHead>
                  <TableHead>计划</TableHead>
                  <TableHead>状态</TableHead>
                  <TableHead>耗时</TableHead>
                  <TableHead className='w-20 text-right'>详情</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {rows.map((run) => (
                  <TableRow key={run.test_run_id}>
                    <TableCell className='font-mono text-xs'>{run.test_run_id}</TableCell>
                    <TableCell className='font-mono text-xs'>{run.plan_id}</TableCell>
                    <TableCell>
                      <StatusBadge status={run.status} />
                    </TableCell>
                    <TableCell className='text-sm'>{run.duration_ms}ms</TableCell>
                    <TableCell>
                      <Button variant='ghost' size='sm' onClick={() => openRun(run)}>
                        查看
                      </Button>
                    </TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          </div>
        )}
      </Main>

      <Dialog open={Boolean(selected)} onOpenChange={(value) => !value && setSelected(null)}>
        <DialogContent className='max-h-[92vh] overflow-y-auto sm:max-w-5xl'>
          <DialogHeader>
            <DialogTitle>{selected?.test_run_id}</DialogTitle>
            <DialogDescription>
              {selected?.plan_id} · {selected?.env_id}
            </DialogDescription>
          </DialogHeader>
          {selected ? <RunDetail run={selected} /> : null}
          {selected ? (
            <div className='mt-4 space-y-3 border-t pt-4'>
              <div className='flex flex-wrap gap-2'>
                <Button
                  variant='outline'
                  size='sm'
                  onClick={() => explain.mutate(selected.test_run_id)}
                  disabled={explain.isPending}
                >
                  <Sparkles className='size-4' />
                  {explain.isPending ? '分析中…' : 'AI 解释'}
                </Button>
                <Button
                  size='sm'
                  onClick={() => repair.mutate(selected.test_run_id)}
                  disabled={repair.isPending}
                >
                  <Wand2 className='size-4' />
                  {repair.isPending ? '修复建议生成中…' : 'AI 修复建议'}
                </Button>
              </div>
              {analysis ? <AnalysisView analysis={analysis} /> : null}
              {repairWarnings.map((warning) => (
                <p key={warning} className='text-xs text-amber-600'>
                  {warning}
                </p>
              ))}
              {repairPlan ? (
                <div className='space-y-2'>
                  <div className='flex items-center justify-between gap-2'>
                    <span className='text-sm font-medium'>{repairPlan.name}（draft）</span>
                    <Button size='sm' onClick={() => saveRepair.mutate(repairPlan)} disabled={saveRepair.isPending}>
                      保存为测试计划
                    </Button>
                  </div>
                  <PlanPreview plan={repairPlan} />
                </div>
              ) : null}
            </div>
          ) : null}
        </DialogContent>
      </Dialog>
    </>
  )
}

function RunDetail({ run }: { run: TestRun }) {
  return (
    <div className='space-y-3'>
      <div className='flex items-center gap-2'>
        <StatusBadge status={run.status} />
        <span className='text-xs text-muted-foreground'>{run.duration_ms}ms</span>
      </div>
      <div className='overflow-hidden rounded-xl border'>
        <Table>
          <TableHeader>
            <TableRow>
              <TableHead>步骤</TableHead>
              <TableHead>请求</TableHead>
              <TableHead>HTTP / 错误</TableHead>
              <TableHead>断言</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {run.results.map((result) => (
              <TableRow key={result.step_id}>
                <TableCell className='font-mono text-xs'>{result.step_id}</TableCell>
                <TableCell className='font-mono text-xs'>
                  {result.method} {result.path}
                </TableCell>
                <TableCell className='font-mono text-xs'>{result.status || result.error || '—'}</TableCell>
                <TableCell className='text-xs'>
                  {result.assertions.map((assertion) => (
                    <div
                      key={`${assertion.target}-${assertion.op}`}
                      className={assertion.status === 'passed' ? '' : 'text-destructive'}
                    >
                      {assertion.target} {assertion.op}：{assertion.status}
                      {assertion.reason ? `（${assertion.reason}）` : ''}
                    </div>
                  ))}
                </TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      </div>
    </div>
  )
}

function AnalysisView({ analysis }: { analysis: AiAnalysis }) {
  return (
    <div className='rounded-xl border bg-muted/30 p-3 text-sm'>
      <div className='flex flex-wrap items-center gap-2'>
        <span className='font-medium'>AI 分析</span>
        <span className='rounded bg-background px-2 py-0.5 font-mono text-xs'>{analysis.classification}</span>
      </div>
      {analysis.summary ? <p className='mt-2 text-muted-foreground'>{analysis.summary}</p> : null}
      <ul className='mt-2 space-y-1'>
        {analysis.findings.map((finding, index) => (
          <li key={`${finding.evidence}-${index}`} className='text-xs'>
            <span className='font-medium'>{finding.conclusion || finding.title || 'finding'}</span>
            {finding.evidence ? <span className='text-muted-foreground'> · {finding.evidence}</span> : null}
            {finding.confidence ? <span className='text-muted-foreground'> · {finding.confidence}</span> : null}
          </li>
        ))}
      </ul>
    </div>
  )
}

function PlanPreview({ plan }: { plan: TestPlan }) {
  return (
    <div className='overflow-hidden rounded-xl border'>
      <Table>
        <TableHeader>
          <TableRow>
            <TableHead>步骤</TableHead>
            <TableHead>请求</TableHead>
            <TableHead>断言</TableHead>
          </TableRow>
        </TableHeader>
        <TableBody>
          {plan.steps.map((step) => (
            <TableRow key={step.id}>
              <TableCell className='font-mono text-xs'>{step.id}</TableCell>
              <TableCell className='font-mono text-xs'>
                {step.request.method} {step.request.path}
              </TableCell>
              <TableCell className='text-xs'>
                {step.assertions.map((assertion) => (
                  <div key={`${assertion.target}-${assertion.op}`}>
                    {assertion.target} {assertion.op} {JSON.stringify(assertion.expected)}
                  </div>
                ))}
              </TableCell>
            </TableRow>
          ))}
        </TableBody>
      </Table>
    </div>
  )
}

function errorText(error: unknown): string {
  if (error instanceof Error) return error.message
  return '操作失败，请重试。'
}
