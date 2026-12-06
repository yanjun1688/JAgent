import { useMemo } from 'react'
import { Link } from '@tanstack/react-router'
import { useQuery } from '@tanstack/react-query'
import { api } from '@/lib/jagent'
import { mergeExecutions, verdictLabel } from '@/lib/executions'
import { formatVerdictAt } from '@/lib/verdicts'
import { EmptyState } from '@/components/empty-state'
import { ErrorState } from '@/components/error-state'
import { Badge } from '@/components/ui/badge'
import { cn } from '@/lib/utils'
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from '@/components/ui/table'

/**
 * 验收记录：跑过什么。
 *
 * 对话执行与检查项执行共用一张表；"怎么跑的"是一列，不是两个入口。
 * 这里只回答"跑过什么"——过没过看「结论」。
 */
export function ExecutionRecords() {
  const runs = useQuery({ queryKey: ['runs', 50], queryFn: () => api.listRuns(50), refetchInterval: 10_000 })
  const tests = useQuery({
    queryKey: ['test-runs'],
    queryFn: () => api.listTestRuns(),
    refetchInterval: 15_000,
  })
  // 检查项执行记录里只有 plan_id；换成检查项名字，列表才读得懂。
  const plans = useQuery({ queryKey: ['test-plans'], queryFn: () => api.listPlans(), staleTime: 30_000 })
  const planNames = useMemo(
    () => new Map((plans.data?.plans ?? []).map((plan) => [plan.plan_id, plan.name || plan.plan_id])),
    [plans.data],
  )

  const rows = useMemo(() => {
    const named = (tests.data?.test_runs ?? []).map((run) => ({
      ...run,
      plan_id: planNames.get(run.plan_id) ?? run.plan_id,
    }))
    return mergeExecutions(runs.data?.runs ?? [], named)
  }, [runs.data, tests.data, planNames])
  const error = runs.error ?? tests.error

  if (error) {
    return (
      <ErrorState
        message={String(error)}
        onRetry={() => {
          void runs.refetch()
          void tests.refetch()
        }}
      />
    )
  }
  if (runs.isPending || tests.isPending) {
    return <p className='text-sm text-muted-foreground'>读取记录中…</p>
  }
  if (rows.length === 0) {
    return (
      <EmptyState
        title='还没有跑过'
        description='去「检查项」生成一批检查，或到「对话」里让它直接跑一次。'
      />
    )
  }

  return (
    <div className='space-y-2'>
      <div className='overflow-hidden rounded-xl border'>
        <Table>
          <TableHeader>
            <TableRow>
              <TableHead>记录</TableHead>
              <TableHead>怎么跑的</TableHead>
              <TableHead>执行</TableHead>
              <TableHead>结论</TableHead>
              <TableHead className='text-right'>时间</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {rows.map((row) => (
              <TableRow key={`${row.kind}-${row.id}`}>
                <TableCell className='max-w-[520px] truncate'>
                  <Link to={row.href} className='font-mono text-xs hover:underline underline-offset-4'>
                    {row.title}
                  </Link>
                </TableCell>
                <TableCell>
                  <Badge variant='outline' className='font-normal'>
                    {row.kindLabel}
                  </Badge>
                </TableCell>
                <TableCell className={cn('text-xs', executionTone(row.status))}>
                  {row.execution}
                </TableCell>
                <TableCell className={cn('text-xs', verdictTone(row.verdict))}>
                  {verdictLabel(row.verdict)}
                </TableCell>
                <TableCell className='text-right text-xs text-muted-foreground'>
                  {formatVerdictAt(row.at)}
                </TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      </div>
      <p className='text-xs text-muted-foreground'>
        这里只记录"跑过什么"。过没过看「结论」；"执行完成"不等于"通过"。
      </p>
    </div>
  )
}

/** 执行状态的语气：跑完了是中性的，只有失败/等待上色。 */
function executionTone(status: string): string {
  if (status === 'failed') return 'text-red-600'
  if (status === 'waiting_human' || status === 'running' || status === 'planning') return 'text-amber-600'
  return 'text-muted-foreground'
}

/** 结论的语气：只有明确通过/未通过才上色；没有结论保持中性。 */
function verdictTone(verdict: string): string {
  if (verdict === 'passed') return 'text-emerald-600'
  if (verdict === 'failed') return 'text-red-600'
  return 'text-muted-foreground'
}
