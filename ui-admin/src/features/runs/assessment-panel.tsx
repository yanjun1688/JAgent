import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { toast } from 'sonner'
import { api } from '@/lib/jagent'
import { outcomeLabel } from '@/lib/verdicts'
import { VerdictBadge } from '@/components/verdict-badge'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'

/**
 * 按标准文档判定（LLM）。
 *
 * 判定不是执行事实：它读「标准文档 + 执行证据」给出过/不过/判不了。
 * 没有文档时后端直接返回"无法判定"，不调模型。
 */
export function AssessmentPanel({ runId }: { runId: string }) {
  const queryClient = useQueryClient()
  const query = useQuery({
    queryKey: ['assessment', runId],
    queryFn: () => api.runAssessment(runId),
    retry: false,
  })
  const run = useMutation({
    mutationFn: () => api.assessRun(runId),
    onSuccess: (data) => {
      queryClient.setQueryData(['assessment', runId], { found: true, run_id: runId, assessment: data })
    },
    onError: (error) => toast.error(String(error)),
  })

  const assessment = query.data?.assessment
  const hasRecord = Boolean(query.data?.found)

  return (
    <Card>
      <CardHeader>
        <CardTitle className='flex items-center gap-2 text-base'>
          按标准判定
          <VerdictBadge outcome={assessment?.overall} />
        </CardTitle>
        <CardDescription>
          {assessment?.summary ||
            (query.data && !hasRecord ? '还没有按标准文档判定。' : '读取中…')}
        </CardDescription>
      </CardHeader>
      <CardContent className='space-y-3'>
        {assessment?.verdicts?.map((verdict, index) => (
          <div key={`${verdict.document}-${index}`} className='rounded-md border p-2 text-sm'>
            <div className='flex items-start justify-between gap-2'>
              <span className='min-w-0'>
                <span className='font-mono text-xs text-muted-foreground'>{verdict.document}</span>
                <span className='ms-2'>{verdict.expectation}</span>
              </span>
              <span
                className={
                  verdict.outcome === 'pass'
                    ? 'shrink-0 text-emerald-600'
                    : verdict.outcome === 'fail'
                      ? 'shrink-0 text-red-600'
                      : 'shrink-0 text-amber-600'
                }
              >
                {outcomeLabel(verdict.outcome)}
              </span>
            </div>
            {verdict.reason ? (
              <p className='mt-1 text-xs text-muted-foreground'>{verdict.reason}</p>
            ) : null}
          </div>
        ))}
        <div className='flex flex-wrap items-center gap-2'>
          <Button size='sm' variant='outline' onClick={() => run.mutate()} disabled={run.isPending}>
            {run.isPending ? '判定中…' : '按标准文档判定'}
          </Button>
          <span className='text-xs text-muted-foreground'>
            依据：{assessment?.documents.join('、') || '（无文档时无法判定）'}
          </span>
        </div>
      </CardContent>
    </Card>
  )
}
