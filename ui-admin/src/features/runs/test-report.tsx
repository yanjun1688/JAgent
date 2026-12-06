import { useQuery } from '@tanstack/react-query'
import { api } from '@/lib/jagent'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import { VerdictBadge } from '@/components/verdict-badge'
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from '@/components/ui/table'

/**
 * 测试报告：逐条断言为什么过/不过。
 *
 * 数据来自本次 run 引用的产物（/api/runs/{id}/test-report），不是模型转述。
 * 没有报告时只说明"没有报告"，绝不显示成"通过"。
 */
export function TestReportPanel({ runId }: { runId: string }) {
  const query = useQuery({
    queryKey: ['test-report', runId],
    queryFn: () => api.runTestReport(runId),
    retry: false,
  })
  const report = query.data

  if (query.error) {
    return (
      <Card>
        <CardHeader>
          <CardTitle className='text-base'>测试报告</CardTitle>
          <CardDescription>读取失败：{String(query.error)}</CardDescription>
        </CardHeader>
      </Card>
    )
  }
  if (!report) {
    return (
      <Card>
        <CardHeader>
          <CardTitle className='text-base'>测试报告</CardTitle>
          <CardDescription>读取中…</CardDescription>
        </CardHeader>
      </Card>
    )
  }
  if (!report.found) {
    return (
      <Card>
        <CardHeader>
          <CardTitle className='text-base'>测试报告</CardTitle>
          <CardDescription>{report.reason ?? '这次执行没有测试报告。'}</CardDescription>
        </CardHeader>
      </Card>
    )
  }

  return (
    <Card>
      <CardHeader>
        <CardTitle className='flex items-center gap-2 text-base'>
          测试报告
          <VerdictBadge outcome={report.status_verdict === 'passed' ? 'pass' : 'fail'} />
        </CardTitle>
        <CardDescription>
          {report.summary || '—'}
          {report.plan_id ? ` · 计划 ${report.plan_id}` : ''}
          {report.test_run_id ? ` · ${report.test_run_id}` : ''}
        </CardDescription>
      </CardHeader>
      <CardContent className='space-y-4'>
        {(report.steps ?? []).map((step) => (
          <div key={step.step_id} className='space-y-2'>
            <div className='flex flex-wrap items-center gap-2 text-xs'>
              <span className='font-mono'>{step.step_id}</span>
              <span className='font-mono text-muted-foreground'>
                {step.method} {step.path}
              </span>
              <span className={step.error ? 'text-red-600' : 'text-muted-foreground'}>
                {step.error ? step.error : `HTTP ${step.status}`}
              </span>
            </div>
            <div className='overflow-hidden rounded-lg border'>
              <Table>
                <TableHeader>
                  <TableRow>
                    <TableHead>断言</TableHead>
                    <TableHead>结果</TableHead>
                    <TableHead>说明</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {(step.assertions ?? []).map((assertion, index) => (
                    <TableRow key={`${step.step_id}-${index}`}>
                      <TableCell className='font-mono text-xs'>
                        {assertion.target} {assertion.op}{' '}
                        {JSON.stringify(assertion.expected)}
                      </TableCell>
                      <TableCell
                        className={
                          assertion.status === 'passed' ? 'text-xs text-emerald-600' : 'text-xs text-red-600'
                        }
                      >
                        {assertion.status === 'passed' ? '过' : '不过'}
                      </TableCell>
                      <TableCell className='max-w-[360px] truncate text-xs text-muted-foreground'>
                        {assertion.reason || `实际 ${JSON.stringify(assertion.actual)}`}
                      </TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
            </div>
          </div>
        ))}
      </CardContent>
    </Card>
  )
}
