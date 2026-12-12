import { useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { api, type ConsoleControl } from '@/lib/jagent'
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from '@/components/ui/card'

const STAGE_LABEL: Record<string, string> = {
  planning: '计划',
  executing: '执行',
  summarizing: '收口',
}

const DECISION_LABEL: Record<string, string> = {
  retry: '重试',
  repair: '局部重跑',
  replan: '重写计划',
  abandon: '放弃',
  escalate: '升级人工',
}

function ms(value?: number | null): string {
  if (value == null) return '—'
  return value >= 1000 ? `${(value / 1000).toFixed(1)}s` : `${value}ms`
}

function clip(text: string, max = 12): string {
  return text.length > max ? `${text.slice(0, max)}…` : text
}

/** 校验问题有两种形状：`{code, detail}`（确定性校验）与 `{kind, detail}`（引用校验）。 */
function issueCode(issue: unknown): string {
  if (issue && typeof issue === 'object') {
    const record = issue as Record<string, unknown>
    return String(record.code ?? record.kind ?? 'issue')
  }
  return 'issue'
}

function issueDetail(issue: unknown): string {
  if (typeof issue === 'string') return issue
  if (issue && typeof issue === 'object') {
    const record = issue as Record<string, unknown>
    if (record.detail != null) return String(record.detail)
    return JSON.stringify(issue)
  }
  return String(issue ?? '')
}

/** 写回正文是落账时的 JSON 字符串；解析失败就原样展示，不吞内容。 */
function prettyPayload(payload: string): string {
  try {
    return JSON.stringify(JSON.parse(payload), null, 2)
  } catch {
    return payload
  }
}

function Row({
  label,
  children,
}: {
  label: string
  children: React.ReactNode
}) {
  return (
    <div className='flex flex-wrap items-baseline gap-x-3 gap-y-1 text-sm'>
      <span className='w-14 shrink-0 text-muted-foreground'>{label}</span>
      <div className='min-w-0 flex-1'>{children}</div>
    </div>
  )
}

/**
 * 控制面：阶段耗时 / 模型分布 / 计划修订 / 承诺裁决 / 写回。
 *
 * 这些是 PES 与"只会跑步骤的脚本"真正的差别，只读展示，不参与任何判定。
 * 写回正文按需再取（`/requests/{id}/writeback`），控件里只留摘要。
 */
export function ControlPlane({
  control,
  runId,
}: {
  control?: ConsoleControl
  runId: string
}) {
  const [showWriteback, setShowWriteback] = useState(false)
  const writebacks = control?.writebacks ?? []
  const writebackQuery = useQuery({
    queryKey: ['writeback', runId],
    queryFn: () => api.requestWriteback(runId),
    enabled: showWriteback && writebacks.length > 0,
    retry: false,
  })

  if (!control) return null

  const stages = Object.entries(control.stages ?? {})
  const models = control.models_by_stage ?? {}
  const totalModels = Object.values(models).reduce((sum, n) => sum + n, 0)
  const executingModels = models.executing ?? 0
  const attempts = control.plan_attempts ?? []
  const rejections = control.plan_rejections ?? []
  const revisions = control.revisions ?? []
  const decisions = control.decisions ?? []

  return (
    <Card>
      <CardHeader>
        <CardTitle className='text-base'>控制面</CardTitle>
        <CardDescription>
          三段各自的耗时与模型调用、计划是否被修订过、失败时怎么裁决、最后写回了什么。
        </CardDescription>
      </CardHeader>
      <CardContent className='space-y-2'>
        <Row label='阶段'>
          {stages.length === 0 ? (
            <span className='text-muted-foreground'>—</span>
          ) : (
            <span>
              {stages
                .map(
                  ([name, stage]) =>
                    `${STAGE_LABEL[name] ?? name} ${ms(stage.duration_ms)}`
                )
                .join(' · ')}
            </span>
          )}
          <span className='ml-2 text-muted-foreground'>
            模型 计划 {models.planning ?? 0} / 执行 {executingModels} / 收口{' '}
            {models.summarizing ?? 0}（合计 {totalModels}）
          </span>
        </Row>

        <Row label='计划'>
          {revisions.length === 0 ? (
            <span>
              v1 冻结，无修订
              {attempts.length > 0 ? (
                <span className='ml-2 text-muted-foreground'>
                  草案 {attempts.length} 次
                </span>
              ) : null}
              {control.degraded ? (
                <span className='ml-2 text-amber-600'>
                  规则兜底（未走模型）
                </span>
              ) : null}
            </span>
          ) : (
            <span className='space-x-2'>
              {revisions.map((revision, index) => (
                <span key={`${revision.version}-${index}`}>
                  v{revision.version}{' '}
                  {DECISION_LABEL[revision.kind] ?? revision.kind}
                  {revision.invalidated?.length
                    ? `（失效 ${revision.invalidated.join(', ')}）`
                    : ''}
                </span>
              ))}
            </span>
          )}

          {rejections.length > 0 ? (
            <details className='mt-2 rounded-md border bg-muted/20 p-2'>
              <summary className='cursor-pointer text-xs'>
                被拒 {rejections.length} 次（展开看校验原因）
              </summary>
              <ul className='mt-2 space-y-2'>
                {rejections.map((rejection, index) => (
                  <li
                    key={`${rejection.attempt}-${index}`}
                    className='rounded-md border bg-background p-2 text-xs'
                  >
                    <p className='font-mono text-muted-foreground'>
                      第 {rejection.attempt ?? '?'} 次草案 · 计划{' '}
                      {clip(String(rejection.plan_hash ?? ''))}
                    </p>
                    {rejection.issues.length ? (
                      <ul className='mt-1 space-y-1'>
                        {rejection.issues.map((issue, issueIndex) => (
                          <li key={issueIndex} className='flex gap-2'>
                            <span className='shrink-0 font-mono text-amber-700 dark:text-amber-300'>
                              {issueCode(issue)}
                            </span>
                            <span className='min-w-0 whitespace-pre-wrap'>
                              {issueDetail(issue)}
                            </span>
                          </li>
                        ))}
                      </ul>
                    ) : (
                      <p className='mt-1 text-muted-foreground'>
                        没有给出原因（老事件）。
                      </p>
                    )}
                  </li>
                ))}
              </ul>
            </details>
          ) : null}
        </Row>

        <Row label='裁决'>
          {decisions.length === 0 ? (
            <span className='text-muted-foreground'>无（执行没有失败）</span>
          ) : (
            <span className='space-x-3'>
              {decisions.map((decision, index) => (
                <span key={`${decision.step_id}-${index}`}>
                  {decision.plan_version ? `v${decision.plan_version} · ` : ''}
                  {decision.step_id}：
                  {DECISION_LABEL[decision.decision] ?? decision.decision}
                  <span className='ml-1 text-muted-foreground'>
                    损伤 {decision.damage?.toFixed?.(2) ?? decision.damage} /
                    阈值{' '}
                    {decision.threshold?.toFixed?.(2) ?? decision.threshold}
                  </span>
                </span>
              ))}
            </span>
          )}
        </Row>

        <Row label='写回'>
          {writebacks.length === 0 ? (
            <span className='text-muted-foreground'>
              无（纯读任务，不需要写回）
            </span>
          ) : (
            <div className='space-y-2'>
              <div className='flex flex-wrap items-center gap-3'>
                {writebacks.map((writeback, index) => (
                  <span
                    key={`${writeback.target}-${index}`}
                    className='font-mono text-xs'
                  >
                    {writeback.target} ·{' '}
                    {clip(String(writeback.payload_digest ?? ''))}
                  </span>
                ))}
                <button
                  type='button'
                  className='text-xs underline underline-offset-4'
                  onClick={() => setShowWriteback((open) => !open)}
                >
                  {showWriteback ? '收起正文' : '查看正文'}
                </button>
              </div>
              {showWriteback ? (
                writebackQuery.isPending ? (
                  <p className='text-xs text-muted-foreground'>读取中…</p>
                ) : writebackQuery.error ? (
                  <p className='text-xs text-destructive'>
                    {String(writebackQuery.error)}
                  </p>
                ) : (
                  <div className='space-y-2'>
                    {Object.entries(writebackQuery.data ?? {}).map(
                      ([target, payload]) => (
                        <div key={target}>
                          <p className='font-mono text-xs text-muted-foreground'>
                            {target}
                          </p>
                          <pre className='mt-1 max-h-56 overflow-auto rounded-md bg-muted/40 p-2 text-xs whitespace-pre-wrap'>
                            {prettyPayload(payload)}
                          </pre>
                        </div>
                      )
                    )}
                  </div>
                )
              ) : null}
            </div>
          )}
        </Row>
      </CardContent>
    </Card>
  )
}
