import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Compass, Save, Sparkles } from 'lucide-react'
import { toast } from 'sonner'
import { api, type AiFinding, type ExploreResult, type TestPlan } from '@/lib/jagent'
import { AppHeader } from '@/components/layout/app-header'
import { Main } from '@/components/layout/main'
import { PageHeader } from '@/components/page-header'
import { Button } from '@/components/ui/button'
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

export function Explore() {
  const queryClient = useQueryClient()
  const specs = useQuery({ queryKey: ['specs'], queryFn: () => api.listSpecs() })
  const [specId, setSpecId] = useState('')
  const [intent, setIntent] = useState('根据业务规则寻找值得补测的接口场景，默认只读。')
  const [result, setResult] = useState<ExploreResult | null>(null)
  const [error, setError] = useState<string | null>(null)

  const rows = specs.data?.specs ?? []
  const explore = useMutation({
    mutationFn: () => api.explore(specId || rows[0]?.spec_id || '', intent),
    onSuccess: (data) => {
      setResult(data)
      setError(null)
    },
    onError: (cause) => setError(errorText(cause)),
  })

  const save = useMutation({
    mutationFn: (plan: TestPlan) => api.createPlan(plan.spec_id, plan),
    onSuccess: () => {
      toast.success('探索草案已保存为测试计划 draft；请到测试计划页 review/批准')
      void queryClient.invalidateQueries({ queryKey: ['test-plans'] })
    },
    onError: (cause) => toast.error(errorText(cause)),
  })

  return (
    <>
      <AppHeader />
      <Main fluid className='flex flex-1 flex-col gap-6'>
        <PageHeader
          title='探索'
          description='AI 根据业务规则提出新场景；只产出 findings + draft，不自动执行、不自动批准。'
        />
        <div className='grid gap-4 rounded-xl border p-4 md:grid-cols-2'>
          <div className='space-y-1.5'>
            <Label className='text-xs'>API 文档</Label>
            <Select value={specId || rows[0]?.spec_id || ''} onValueChange={setSpecId}>
              <SelectTrigger>
                <SelectValue placeholder='选择已导入的 Spec' />
              </SelectTrigger>
              <SelectContent>
                {rows.map((spec) => (
                  <SelectItem key={spec.spec_id} value={spec.spec_id}>
                    {spec.name || spec.spec_id}（{spec.operation_count} 接口）
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
          </div>
          <div className='space-y-1.5'>
            <Label className='text-xs'>探索意图</Label>
            <Textarea
              rows={3}
              value={intent}
              onChange={(event) => setIntent(event.target.value)}
              placeholder='例如：围绕库存不足、重复支付、取消订单寻找边界场景。'
            />
          </div>
          <div className='md:col-span-2'>
            <Button onClick={() => explore.mutate()} disabled={explore.isPending || rows.length === 0}>
              <Compass className='size-4' />
              {explore.isPending ? '探索中…' : '开始探索'}
            </Button>
          </div>
          {error ? <p className='text-sm text-destructive md:col-span-2'>{error}</p> : null}
        </div>

        {result ? (
          <div className='space-y-4'>
            {result.warnings.map((warning) => (
              <p key={warning} className='text-xs text-amber-600'>
                {warning}
              </p>
            ))}
            <Findings findings={result.findings} />
            {result.plan ? (
              <div className='space-y-2'>
                <div className='flex flex-wrap items-center justify-between gap-2'>
                  <div>
                    <span className='text-sm font-medium'>{result.plan.name}</span>
                    <span className='ml-2 text-xs text-muted-foreground'>draft</span>
                  </div>
                  <Button size='sm' onClick={() => save.mutate(result.plan!)} disabled={save.isPending}>
                    <Save className='size-4' />
                    保存为测试计划
                  </Button>
                </div>
                <PlanPreview plan={result.plan} />
              </div>
            ) : (
              <p className='text-sm text-muted-foreground'>模型只给了 findings，没有候选 TestPlan。</p>
            )}
          </div>
        ) : null}
      </Main>
    </>
  )
}

function Findings({ findings }: { findings: AiFinding[] }) {
  if (findings.length === 0) return null
  return (
    <div className='grid gap-2 md:grid-cols-2'>
      {findings.map((finding, index) => (
        <div key={`${finding.title}-${index}`} className='rounded-xl border p-3'>
          <div className='flex items-center gap-2'>
            <Sparkles className='size-4 text-muted-foreground' />
            <span className='text-sm font-medium'>{finding.title || '探索发现'}</span>
            {finding.risk ? <span className='text-xs text-muted-foreground'>{finding.risk}</span> : null}
          </div>
          {finding.business ? <p className='mt-1 text-xs'>{finding.business}</p> : null}
          {finding.evidence ? <p className='mt-1 text-xs text-muted-foreground'>{finding.evidence}</p> : null}
        </div>
      ))}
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
