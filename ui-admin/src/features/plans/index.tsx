import { useMemo, useState } from 'react'
import { Link } from '@tanstack/react-router'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { FlaskConical, Play, Plus, ShieldCheck, Sparkles, Trash2 } from 'lucide-react'
import { toast } from 'sonner'
import { api, type DesignResponse, type TestPlan, type TestRun } from '@/lib/jagent'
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
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog'
import { Label } from '@/components/ui/label'
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select'
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from '@/components/ui/table'
import { Textarea } from '@/components/ui/textarea'

export function Plans() {
  const queryClient = useQueryClient()
  const specs = useQuery({ queryKey: ['specs'], queryFn: () => api.listSpecs() })
  const plans = useQuery({ queryKey: ['test-plans'], queryFn: () => api.listPlans() })
  const [open, setOpen] = useState(false)
  const [specId, setSpecId] = useState('')
  const [intent, setIntent] = useState('对核心接口做只读冒烟，覆盖列表、详情和 404。')
  const [design, setDesign] = useState<DesignResponse | null>(null)
  const [selectedId, setSelectedId] = useState<string | null>(null)
  const [runResult, setRunResult] = useState<TestRun | null>(null)
  const [error, setError] = useState<string | null>(null)

  const rows = plans.data?.plans ?? []
  const specRows = specs.data?.specs ?? []
  const detail = useQuery({
    queryKey: ['test-plan', selectedId],
    queryFn: () => api.getPlan(selectedId!),
    enabled: Boolean(selectedId),
  })

  const designMutation = useMutation({
    mutationFn: () => api.designPlan(specId || specRows[0]?.spec_id || '', intent),
    onSuccess: (result) => {
      setDesign(result)
      setError(null)
    },
    onError: (cause) => setError(errorText(cause)),
  })

  const saveMutation = useMutation({
    mutationFn: () => api.createPlan(specId || specRows[0]?.spec_id || '', design!.plan),
    onSuccess: () => {
      toast.success('测试计划已保存为 draft')
      setOpen(false)
      setDesign(null)
      void queryClient.invalidateQueries({ queryKey: ['test-plans'] })
    },
    onError: (cause) => setError(errorText(cause)),
  })

  const approve = useMutation({
    mutationFn: (planId: string) => api.approvePlan(planId),
    onSuccess: () => {
      toast.success('测试计划已批准')
      void queryClient.invalidateQueries({ queryKey: ['test-plans'] })
      void queryClient.invalidateQueries({ queryKey: ['test-plan', selectedId] })
    },
    onError: (cause) => toast.error(errorText(cause)),
  })

  const run = useMutation({
    mutationFn: (plan: TestPlan) => {
      const writes = hasWriteSteps(plan)
      if (writes && !window.confirm('这个计划包含写请求。确认以测试环境身份执行写操作？')) {
        throw new Error('已取消写操作')
      }
      return api.runPlan(plan.plan_id, writes)
    },
    onSuccess: (result) => {
      setRunResult(result.test_run)
      toast.success(result.test_run.status === 'passed' ? '测试通过' : '测试未通过')
      void queryClient.invalidateQueries({ queryKey: ['test-runs'] })
    },
    onError: (cause) => toast.error(errorText(cause)),
  })

  const remove = useMutation({
    mutationFn: (planId: string) => api.deletePlan(planId),
    onSuccess: () => {
      toast.success('测试计划已删除')
      setSelectedId(null)
      void queryClient.invalidateQueries({ queryKey: ['test-plans'] })
    },
    onError: (cause) => toast.error(errorText(cause)),
  })

  const preview = design?.plan ?? detail.data?.plan ?? null
  const previewWrites = useMemo(() => (preview ? hasWriteSteps(preview) : false), [preview])

  return (
    <>
      <AppHeader />
      <Main fluid className='flex flex-1 flex-col gap-6'>
        <PageHeader
          title='检查项'
          description='一条检查项 = 一个接口 + 一条期望。先导入接口文档，让 AI 生成，再改、批准、跑。'
          actions={
            <div className='flex gap-2'>
              <Button variant='outline' asChild>
                <Link to='/explore'>
                  <Sparkles className='size-4' />
                  AI 补场景
                </Link>
              </Button>
              <Button onClick={() => setOpen(true)}>
                <Plus className='size-4' />
                生成检查项
              </Button>
            </div>
          }
        />

        {plans.error ? (
          <ErrorState message={errorText(plans.error)} onRetry={() => void plans.refetch()} />
        ) : plans.isPending ? (
          <p className='text-sm text-muted-foreground'>读取中…</p>
        ) : rows.length === 0 ? (
          <EmptyState
            title='还没有检查项'
            description='先导入接口文档，再让 AI 生成一批检查项；也可以直接对话跑一次。'
            icon={FlaskConical}
            action={
              <div className='flex flex-wrap justify-center gap-2'>
                <Button size='sm' onClick={() => setOpen(true)}>
                  生成检查项
                </Button>
                <Button size='sm' variant='outline' asChild>
                  <Link to='/specs'>导入接口文档</Link>
                </Button>
              </div>
            }
          />
        ) : (
          <div className='overflow-hidden rounded-xl border'>
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>检查项</TableHead>
                  <TableHead>被测系统 / 接口文档</TableHead>
                  <TableHead>状态</TableHead>
                  <TableHead className='w-40 text-right'>操作</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {rows.map((row) => (
                  <TableRow key={row.plan_id}>
                    <TableCell>
                      <button
                        type='button'
                        className='text-left'
                        onClick={() => {
                          setSelectedId(row.plan_id)
                          setRunResult(null)
                        }}
                      >
                        <span className='block font-medium'>{row.name || row.plan_id}</span>
                        <span className='font-mono text-xs text-muted-foreground'>{row.plan_id}</span>
                      </button>
                    </TableCell>
                    <TableCell>
                      <div className='flex flex-col gap-0.5 text-sm'>
                        <span className='font-mono text-xs'>{row.env_id}</span>
                        <span className='font-mono text-xs text-muted-foreground'>{row.spec_id}</span>
                      </div>
                    </TableCell>
                    <TableCell>
                      <StatusBadge status={row.status} />
                    </TableCell>
                    <TableCell>
                      <div className='flex justify-end gap-1'>
                        {row.status !== 'approved' ? (
                          <Button variant='ghost' size='sm' onClick={() => approve.mutate(row.plan_id)}>
                            <ShieldCheck className='size-4' />
                            批准
                          </Button>
                        ) : null}
                        <Button variant='ghost' size='icon' onClick={() => setSelectedId(row.plan_id)}>
                          <Play className='size-4' />
                        </Button>
                        <Button
                          variant='ghost'
                          size='icon'
                          className='text-destructive'
                          onClick={() => {
                            if (window.confirm(`删除 ${row.plan_id}？`)) remove.mutate(row.plan_id)
                          }}
                        >
                          <Trash2 className='size-4' />
                        </Button>
                      </div>
                    </TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          </div>
        )}
      </Main>

      <Dialog open={open} onOpenChange={setOpen}>
        <DialogContent className='max-h-[92vh] overflow-y-auto sm:max-w-4xl'>
          <DialogHeader>
            <DialogTitle>生成检查项</DialogTitle>
            <DialogDescription>
              AI 只生成草案；保存后仍需批准。不会自动跑，也不会改断言。
            </DialogDescription>
          </DialogHeader>
          <div className='grid gap-4 py-2'>
            <div className='grid grid-cols-2 gap-3'>
              <div className='space-y-1.5'>
                <Label className='text-xs'>API 文档</Label>
                <Select value={specId || specRows[0]?.spec_id || ''} onValueChange={setSpecId}>
                  <SelectTrigger>
                    <SelectValue placeholder='选择已导入的 Spec' />
                  </SelectTrigger>
                  <SelectContent>
                    {specRows.map((spec) => (
                      <SelectItem key={spec.spec_id} value={spec.spec_id}>
                        {spec.name || spec.spec_id}（{spec.operation_count} 接口）
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
              </div>
              <div className='space-y-1.5'>
                <Label className='text-xs'>目标</Label>
                <Textarea
                  rows={5}
                  value={intent}
                  onChange={(event) => setIntent(event.target.value)}
                  placeholder='例如：测下单主链路，覆盖库存不足和取消订单。'
                />
              </div>
            </div>
            {error ? <p className='text-sm text-destructive'>{error}</p> : null}

            {design ? (
              <div className='space-y-2'>
                <div className='flex flex-wrap items-center gap-2'>
                  <span className='text-sm font-medium'>{design.plan.name}</span>
                  <StatusBadge status={design.plan.status} />
                  <span className='text-xs text-muted-foreground'>
                    {design.plan.steps.length} 步 · {previewWrites ? '含写请求' : '只读'}
                  </span>
                </div>
                {design.warnings.map((warning) => (
                  <p key={warning} className='text-xs text-amber-600'>
                    {warning}
                  </p>
                ))}
                <PlanSteps plan={design.plan} />
              </div>
            ) : null}
          </div>
          <DialogFooter>
            <Button variant='outline' onClick={() => setOpen(false)}>
              取消
            </Button>
            <Button
              variant='outline'
              onClick={() => designMutation.mutate()}
              disabled={designMutation.isPending || specRows.length === 0}
            >
              {designMutation.isPending ? '生成中…' : '生成检查项草案'}
            </Button>
            <Button
              onClick={() => saveMutation.mutate()}
              disabled={!design || saveMutation.isPending}
            >
              保存为检查项
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      <Dialog open={Boolean(selectedId)} onOpenChange={(value) => !value && setSelectedId(null)}>
        <DialogContent className='max-h-[92vh] overflow-y-auto sm:max-w-5xl'>
          <DialogHeader>
            <DialogTitle>{detail.data?.plan.name || selectedId}</DialogTitle>
            <DialogDescription>
              批准后才能跑。一次跑的结果不影响检查项本身；断言失败不会被“修复”成通过。
            </DialogDescription>
          </DialogHeader>
          {detail.error ? (
            <ErrorState message={errorText(detail.error)} />
          ) : detail.isPending || !preview ? (
            <p className='text-sm text-muted-foreground'>读取中…</p>
          ) : (
            <div className='space-y-4'>
              <div className='flex flex-wrap items-center gap-2'>
                <StatusBadge status={preview.status} />
                <span className='text-xs text-muted-foreground'>
                  {preview.steps.length} 步 · {previewWrites ? '含写请求' : '只读'}
                </span>
                {preview.status !== 'approved' ? (
                  <Button size='sm' variant='outline' onClick={() => approve.mutate(preview.plan_id)}>
                    <ShieldCheck className='size-4' />
                    批准
                  </Button>
                ) : (
                  <Button size='sm' onClick={() => run.mutate(preview)} disabled={run.isPending}>
                    <Play className='size-4' />
                    {run.isPending ? '跑动中…' : '跑一次'}
                  </Button>
                )}
              </div>
              <PlanSteps plan={preview} />
              {runResult ? <RunReport run={runResult} /> : null}
            </div>
          )}
        </DialogContent>
      </Dialog>
    </>
  )
}

function PlanSteps({ plan }: { plan: TestPlan }) {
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

function RunReport({ run }: { run: TestRun }) {
  return (
    <div className='space-y-2'>
      <div className='flex items-center gap-2'>
        <span className='text-sm font-medium'>测试结果</span>
        <StatusBadge status={run.status} />
        <span className='text-xs text-muted-foreground'>{run.duration_ms}ms</span>
      </div>
      <div className='overflow-hidden rounded-xl border'>
        <Table>
          <TableHeader>
            <TableRow>
              <TableHead>步骤</TableHead>
              <TableHead>HTTP</TableHead>
              <TableHead>断言</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {run.results.map((result) => (
              <TableRow key={result.step_id}>
                <TableCell className='font-mono text-xs'>{result.step_id}</TableCell>
                <TableCell className='font-mono text-xs'>{result.status || result.error || '—'}</TableCell>
                <TableCell className='text-xs'>
                  {result.assertions.map((assertion) => (
                    <div key={`${assertion.target}-${assertion.op}`} className={assertion.status === 'passed' ? '' : 'text-destructive'}>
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

function hasWriteSteps(plan: TestPlan): boolean {
  return plan.steps.some((step) => ['POST', 'PUT', 'PATCH', 'DELETE'].includes(step.request.method.toUpperCase()))
}

function errorText(error: unknown): string {
  if (error instanceof Error) return error.message
  return '操作失败，请重试。'
}
