import { useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { Activity } from 'lucide-react'
import { api, type TestRun } from '@/lib/jagent'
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
  const query = useQuery({ queryKey: ['test-runs'], queryFn: () => api.listTestRuns() })
  const [selected, setSelected] = useState<TestRun | null>(null)
  const rows = query.data?.test_runs ?? []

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
                      <Button variant='ghost' size='sm' onClick={() => setSelected(run)}>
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
