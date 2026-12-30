import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import {
  CheckCircle2,
  Download,
  Eye,
  GitFork,
  Play,
  ShieldAlert,
  Sparkles,
  XCircle,
} from 'lucide-react'
import ReactMarkdown from 'react-markdown'
import remarkGfm from 'remark-gfm'
import { toast } from 'sonner'
import {
  api,
  friendlyErrorMessage,
  type StudioProject,
  type StudioRunDoc,
  type StudioRunStep,
} from '@/lib/jagent'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select'
import { Switch } from '@/components/ui/switch'
import { Textarea } from '@/components/ui/textarea'

function statusVariant(
  status: string
): 'default' | 'secondary' | 'destructive' | 'outline' {
  if (status === 'completed' || status === 'passed') return 'default'
  if (status === 'failed' || status === 'rejected') return 'destructive'
  if (status === 'waiting_human') return 'outline'
  return 'secondary'
}

export function RunnerTab({ project }: { project: StudioProject }) {
  const qc = useQueryClient()
  const defaultBase = project.base_url || project.servers[0] || ''
  const [baseUrl, setBaseUrl] = useState(defaultBase)
  const [credentialId, setCredentialId] = useState(
    project.credential_id || '__none__'
  )
  const [requireWriteApproval, setRequireWriteApproval] = useState(true)
  const [planSteps, setPlanSteps] = useState<StudioRunStep[] | null>(null)
  const [activeRunId, setActiveRunId] = useState<string>('')
  const [forkStepIndex, setForkStepIndex] = useState<number | null>(null)
  const [forkBodyText, setForkBodyText] = useState('{}')

  const credsQuery = useQuery({
    queryKey: ['credentials'],
    queryFn: () => api.listCredentials(),
  })

  const runsQuery = useQuery({
    queryKey: ['studio-runs', project.id],
    queryFn: () => api.listStudioRuns(project.id),
  })

  const casesQuery = useQuery({
    queryKey: ['studio-cases', project.id],
    queryFn: () => api.getStudioCases(project.id),
  })
  const savedCasesCount = (casesQuery.data?.cases ?? []).filter(
    (c) => c.enabled !== false
  ).length

  const runs = runsQuery.data?.runs ?? []
  const activeRun: StudioRunDoc | null =
    runs.find((r) => r.run_id === activeRunId) ?? runs[0] ?? null

  const effectiveBaseUrl = baseUrl.trim() || defaultBase
  const effectiveCredentialId =
    credentialId === '__none__' ? '' : credentialId.trim()

  const planMut = useMutation({
    mutationFn: () =>
      api.planStudioRun(project.id, {
        base_url: effectiveBaseUrl,
        credential_id: effectiveCredentialId,
        require_write_approval: requireWriteApproval,
      }),
    onSuccess: (res) => {
      setPlanSteps(res.steps)
      toast.success(`预演完成：共 ${res.steps.length} 步拓扑执行契约`)
    },
    onError: (err) => toast.error(friendlyErrorMessage(err)),
  })

  const startMut = useMutation({
    mutationFn: () =>
      api.startStudioRun(project.id, {
        base_url: effectiveBaseUrl,
        credential_id: effectiveCredentialId,
        require_write_approval: requireWriteApproval,
      }),
    onSuccess: (run) => {
      setActiveRunId(run.run_id)
      setPlanSteps(null)
      qc.invalidateQueries({ queryKey: ['studio-runs', project.id] })
      if (run.status === 'waiting_human') {
        toast.info('执行已暂停在写操作审批门禁，等待人工确认')
      } else {
        toast.success(`执行结束：${run.status}`)
      }
    },
    onError: (err) => toast.error(friendlyErrorMessage(err)),
  })

  const decideMut = useMutation({
    mutationFn: ({
      runId,
      decision,
    }: {
      runId: string
      decision: 'approve' | 'reject'
    }) => api.decideStudioRun(runId, decision),
    onSuccess: (run) => {
      setActiveRunId(run.run_id)
      qc.invalidateQueries({ queryKey: ['studio-runs', project.id] })
      toast.success(`审批结果已处理，当前状态：${run.status}`)
    },
    onError: (err) => toast.error(friendlyErrorMessage(err)),
  })

  const forkMut = useMutation({
    mutationFn: ({
      runId,
      fromStepIndex,
      body,
    }: {
      runId: string
      fromStepIndex: number
      body: unknown
    }) => api.forkStudioRun(runId, fromStepIndex, { body }),
    onSuccess: (run) => {
      setActiveRunId(run.run_id)
      setForkStepIndex(null)
      qc.invalidateQueries({ queryKey: ['studio-runs', project.id] })
      toast.success(`已从第 ${run.forked_from_step ?? 0} 步分叉重跑`)
    },
    onError: (err) => toast.error(friendlyErrorMessage(err)),
  })

  const diagnoseMut = useMutation({
    mutationFn: (runId: string) => api.diagnoseStudioRun(runId),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['studio-runs', project.id] })
      toast.success('AI 根因诊断完成')
    },
    onError: (err) => toast.error(friendlyErrorMessage(err)),
  })

  const reportMut = useMutation({
    mutationFn: (runId: string) => api.getStudioRunReport(runId),
    onSuccess: (markdown, runId) => {
      const blob = new Blob([markdown], { type: 'text/markdown;charset=utf-8' })
      const url = URL.createObjectURL(blob)
      const a = document.createElement('a')
      a.href = url
      a.download = `verification-report-${runId}.md`
      a.click()
      URL.revokeObjectURL(url)
      toast.success('已导出 Markdown 发版验真报告')
    },
    onError: (err) => toast.error(friendlyErrorMessage(err)),
  })

  const handleConfirmFork = () => {
    if (!activeRun || forkStepIndex === null) return
    let parsed: unknown
    try {
      parsed = forkBodyText.trim() ? JSON.parse(forkBodyText) : {}
    } catch {
      toast.error('分叉参数必须是合法 JSON')
      return
    }
    forkMut.mutate({
      runId: activeRun.run_id,
      fromStepIndex: forkStepIndex,
      body: parsed,
    })
  }

  return (
    <div className='space-y-4'>
      <Card>
        <CardHeader>
          <CardTitle className='text-base'>受控执行配置（PES 契约）</CardTitle>
        </CardHeader>
        <CardContent className='space-y-4'>
          <div className='grid gap-4 md:grid-cols-3'>
            <div className='space-y-1.5'>
              <Label htmlFor='runner-base-url'>目标服务 Base URL</Label>
              <Input
                id='runner-base-url'
                placeholder='http://127.0.0.1:8100'
                value={baseUrl}
                onChange={(e) => setBaseUrl(e.target.value)}
              />
            </div>

            <div className='space-y-1.5'>
              <Label>服务端凭据注入（防泄漏）</Label>
              <Select value={credentialId} onValueChange={setCredentialId}>
                <SelectTrigger>
                  <SelectValue placeholder='选择凭据（可选）' />
                </SelectTrigger>
                <SelectContent>
                  <SelectItem value='__none__'>不绑定凭据</SelectItem>
                  {(credsQuery.data?.credentials ?? []).map((c) => (
                    <SelectItem key={c.cred_id} value={c.cred_id}>
                      {c.name} ({c.scheme})
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </div>

            <div className='flex items-end pb-2'>
              <label className='flex cursor-pointer items-center gap-2 text-sm'>
                <Switch
                  checked={requireWriteApproval}
                  onCheckedChange={setRequireWriteApproval}
                />
                写操作（POST/PUT/PATCH/DELETE）启用人工审批门禁
              </label>
            </div>
          </div>

          <div className='flex flex-wrap items-center gap-2'>
            <Button
              variant='outline'
              onClick={() => planMut.mutate()}
              disabled={planMut.isPending || savedCasesCount === 0}
            >
              <Eye className='mr-1 h-4 w-4' />
              {planMut.isPending ? '预演中...' : '预演计划 (Dry-Run)'}
            </Button>
            <Button
              onClick={() => startMut.mutate()}
              disabled={startMut.isPending || savedCasesCount === 0}
            >
              <Play className='mr-1 h-4 w-4' />
              {startMut.isPending ? '执行中...' : '开始受控执行'}
            </Button>
            {savedCasesCount === 0 && (
              <span className='text-muted-foreground text-xs'>
                当前暂无已保存用例，请先前往「AI 用例工坊」生成用例。
              </span>
            )}
          </div>
        </CardContent>
      </Card>

      {planSteps && (
        <Card>
          <CardHeader>
            <CardTitle className='text-base'>
              拓扑执行契约预览（共 {planSteps.length} 步）
            </CardTitle>
          </CardHeader>
          <CardContent className='space-y-2'>
            {planSteps.length === 0 ? (
              <p className='text-muted-foreground text-sm'>
                当前没有已启用的测试用例，请先在「AI 用例工坊」生成并保存用例。
              </p>
            ) : (
              planSteps.map((s) => (
                <div
                  key={s.step_id}
                  className='flex flex-wrap items-center justify-between gap-2 rounded-md border p-2.5 text-sm'
                >
                  <div className='flex items-center gap-2'>
                    <Badge variant='outline'>#{s.step_index + 1}</Badge>
                    <Badge variant='secondary'>{s.method}</Badge>
                    <span className='font-mono text-xs'>{s.path}</span>
                    <span className='text-muted-foreground'>{s.name}</span>
                  </div>
                  <div className='flex items-center gap-2'>
                    {s.needs_approval && (
                      <Badge variant='outline'>需人工审批</Badge>
                    )}
                    <Badge variant='secondary'>{s.category}</Badge>
                  </div>
                </div>
              ))
            )}
          </CardContent>
        </Card>
      )}

      <Card>
        <CardHeader className='flex flex-row flex-wrap items-center justify-between gap-2'>
          <div className='flex items-center gap-2'>
            <CardTitle className='text-base'>执行账本与回放</CardTitle>
            {activeRun && (
              <>
                <Badge variant={statusVariant(activeRun.status)}>
                  {activeRun.status}
                </Badge>
                {activeRun.parent_run_id && (
                  <Badge variant='outline'>
                    分叉自 {activeRun.parent_run_id} #
                    {(activeRun.forked_from_step ?? 0) + 1}
                  </Badge>
                )}
                {activeRun.audit_digest && (
                  <Badge variant='secondary' className='font-mono text-xs'>
                    摘要 {activeRun.audit_digest.slice(0, 12)}
                  </Badge>
                )}
              </>
            )}
          </div>

          <div className='flex flex-wrap items-center gap-2'>
            {runs.length > 0 && (
              <Select
                value={activeRun?.run_id ?? ''}
                onValueChange={(val) => {
                  setActiveRunId(val)
                  setForkStepIndex(null)
                }}
              >
                <SelectTrigger className='w-56'>
                  <SelectValue placeholder='选择历史执行记录' />
                </SelectTrigger>
                <SelectContent>
                  {runs.map((r) => (
                    <SelectItem key={r.run_id} value={r.run_id}>
                      {r.run_id} ({r.status})
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            )}
            {activeRun && (
              <>
                <Button
                  size='sm'
                  variant='outline'
                  onClick={() => diagnoseMut.mutate(activeRun.run_id)}
                  disabled={diagnoseMut.isPending}
                >
                  <Sparkles className='mr-1 h-4 w-4' />
                  {diagnoseMut.isPending ? '诊断中...' : 'AI 根因诊断'}
                </Button>
                <Button
                  size='sm'
                  variant='outline'
                  onClick={() => reportMut.mutate(activeRun.run_id)}
                  disabled={reportMut.isPending}
                >
                  <Download className='mr-1 h-4 w-4' />
                  导出验真报告 (.md)
                </Button>
              </>
            )}
          </div>
        </CardHeader>

        <CardContent className='space-y-3'>
          {!activeRun ? (
            <p className='text-muted-foreground text-sm'>
              暂无执行记录。点击「开始受控执行」发起一次契约验真。
            </p>
          ) : (
            <>
              {activeRun.status === 'waiting_human' &&
                activeRun.pending_approval && (
                  <div className='rounded-md border border-amber-500/40 bg-amber-500/10 p-3 text-sm'>
                    <div className='flex flex-wrap items-center justify-between gap-2'>
                      <div className='flex items-center gap-2 font-medium'>
                        <ShieldAlert className='h-4 w-4 text-amber-600' />
                        <span>
                          写操作审批门禁：#
                          {activeRun.pending_approval.step_index + 1}{' '}
                          {activeRun.pending_approval.name}
                        </span>
                      </div>
                      <div className='flex items-center gap-2'>
                        <Button
                          size='sm'
                          onClick={() =>
                            decideMut.mutate({
                              runId: activeRun.run_id,
                              decision: 'approve',
                            })
                          }
                          disabled={decideMut.isPending}
                        >
                          <CheckCircle2 className='mr-1 h-4 w-4' />
                          批准继续
                        </Button>
                        <Button
                          size='sm'
                          variant='destructive'
                          onClick={() =>
                            decideMut.mutate({
                              runId: activeRun.run_id,
                              decision: 'reject',
                            })
                          }
                          disabled={decideMut.isPending}
                        >
                          <XCircle className='mr-1 h-4 w-4' />
                          拒绝终止
                        </Button>
                      </div>
                    </div>
                    <p className='text-muted-foreground mt-1 font-mono text-xs'>
                      {activeRun.pending_approval.method}{' '}
                      {activeRun.pending_approval.url}
                    </p>
                    {activeRun.pending_approval.body_preview && (
                      <pre className='bg-background/80 mt-2 max-h-32 overflow-auto rounded p-2 text-xs'>
                        {activeRun.pending_approval.body_preview}
                      </pre>
                    )}
                  </div>
                )}

              {activeRun.diagnosis && (
                <div className='rounded-md border bg-muted/40 p-3 text-sm'>
                  <div className='mb-1.5 font-medium'>AI 根因诊断</div>
                  <div className='prose prose-sm dark:prose-invert max-w-none text-xs leading-relaxed'>
                    <ReactMarkdown remarkPlugins={[remarkGfm]}>
                      {activeRun.diagnosis}
                    </ReactMarkdown>
                  </div>
                </div>
              )}

              <div className='space-y-2'>
                {activeRun.steps.map((step) => (
                  <div
                    key={step.step_id}
                    className='rounded-md border p-3 text-sm'
                  >
                    <div className='flex flex-wrap items-center justify-between gap-2'>
                      <div className='flex flex-wrap items-center gap-2'>
                        <Badge variant='outline'>#{step.step_index + 1}</Badge>
                        <Badge variant='secondary'>{step.method}</Badge>
                        <span className='font-mono text-xs'>{step.path}</span>
                        <span className='font-medium'>{step.name}</span>
                        <Badge variant={statusVariant(step.status)}>
                          {step.status}
                        </Badge>
                        {step.status_code !== null && (
                          <Badge variant='outline'>
                            HTTP {step.status_code}
                          </Badge>
                        )}
                        <span className='text-muted-foreground text-xs'>
                          {step.latency_ms} ms
                        </span>
                      </div>

                      <Button
                        size='sm'
                        variant='ghost'
                        onClick={() => {
                          if (forkStepIndex === step.step_index) {
                            setForkStepIndex(null)
                          } else {
                            setForkStepIndex(step.step_index)
                            setForkBodyText(
                              JSON.stringify(step.body ?? {}, null, 2)
                            )
                          }
                        }}
                      >
                        <GitFork className='mr-1 h-4 w-4' />
                        从该步改参分叉重跑
                      </Button>
                    </div>

                    {step.failures.length > 0 && (
                      <ul className='mt-2 list-disc pl-5 text-xs text-red-600'>
                        {step.failures.map((f, idx) => (
                          <li key={idx}>{f}</li>
                        ))}
                      </ul>
                    )}

                    {forkStepIndex === step.step_index && (
                      <div className='mt-3 space-y-2 rounded-md border bg-muted/30 p-3'>
                        <Label className='text-xs'>
                          覆盖第 #{step.step_index + 1} 步请求体（JSON）
                        </Label>
                        <Textarea
                          rows={4}
                          className='font-mono text-xs'
                          value={forkBodyText}
                          onChange={(e) => setForkBodyText(e.target.value)}
                        />
                        <div className='flex gap-2'>
                          <Button
                            size='sm'
                            onClick={handleConfirmFork}
                            disabled={forkMut.isPending}
                          >
                            {forkMut.isPending ? '分叉执行中...' : '确认分叉重跑'}
                          </Button>
                          <Button
                            size='sm'
                            variant='outline'
                            onClick={() => setForkStepIndex(null)}
                          >
                            取消
                          </Button>
                        </div>
                      </div>
                    )}

                    {(step.response_excerpt ||
                      Object.keys(step.extracted || {}).length > 0) && (
                      <details className='mt-2 text-xs'>
                        <summary className='text-muted-foreground cursor-pointer'>
                          查看响应摘要与提取变量
                        </summary>
                        {Object.keys(step.extracted || {}).length > 0 && (
                          <pre className='bg-muted mt-1.5 overflow-auto rounded p-2'>
                            提取变量: {JSON.stringify(step.extracted, null, 2)}
                          </pre>
                        )}
                        {step.response_excerpt && (
                          <pre className='bg-muted mt-1.5 max-h-40 overflow-auto rounded p-2'>
                            {step.response_excerpt}
                          </pre>
                        )}
                      </details>
                    )}
                  </div>
                ))}
              </div>
            </>
          )}
        </CardContent>
      </Card>
    </div>
  )
}
