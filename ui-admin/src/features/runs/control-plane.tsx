import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import type { ConsoleControl } from '@/lib/jagent'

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

function Row({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <div className='flex flex-wrap items-baseline gap-x-3 gap-y-1 text-sm'>
      <span className='w-14 shrink-0 text-muted-foreground'>{label}</span>
      <span className='min-w-0 flex-1'>{children}</span>
    </div>
  )
}

/**
 * 控制面：阶段耗时 / 模型分布 / 计划修订 / 承诺裁决 / 写回。
 *
 * 这些是 PES 与"只会跑步骤的脚本"真正的差别，只读展示，不参与任何判定。
 */
export function ControlPlane({ control }: { control?: ConsoleControl }) {
  if (!control) return null

  const stages = Object.entries(control.stages ?? {})
  const models = control.models_by_stage ?? {}
  const totalModels = Object.values(models).reduce((sum, n) => sum + n, 0)
  const executingModels = models.executing ?? 0
  const attempts = control.plan_attempts ?? []
  const rejections = control.plan_rejections ?? []
  const revisions = control.revisions ?? []
  const decisions = control.decisions ?? []
  const writebacks = control.writebacks ?? []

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
                  {rejections.length > 0 ? `，被拒 ${rejections.length} 次` : ''}
                </span>
              ) : null}
              {control.degraded ? (
                <span className='ml-2 text-amber-600'>规则兜底（未走模型）</span>
              ) : null}
            </span>
          ) : (
            <span className='space-x-2'>
              {revisions.map((revision, index) => (
                <span key={`${revision.version}-${index}`}>
                  v{revision.version} {DECISION_LABEL[revision.kind] ?? revision.kind}
                  {revision.invalidated?.length ? `（失效 ${revision.invalidated.join(', ')}）` : ''}
                </span>
              ))}
            </span>
          )}
        </Row>

        <Row label='裁决'>
          {decisions.length === 0 ? (
            <span className='text-muted-foreground'>无（执行没有失败）</span>
          ) : (
            <span className='space-x-3'>
              {decisions.map((decision, index) => (
                <span key={`${decision.step_id}-${index}`}>
                  {decision.plan_version ? `v${decision.plan_version} · ` : ''}
                  {decision.step_id}：{DECISION_LABEL[decision.decision] ?? decision.decision}
                  <span className='ml-1 text-muted-foreground'>
                    损伤 {decision.damage?.toFixed?.(2) ?? decision.damage} / 阈值{' '}
                    {decision.threshold?.toFixed?.(2) ?? decision.threshold}
                  </span>
                </span>
              ))}
            </span>
          )}
        </Row>

        <Row label='写回'>
          {writebacks.length === 0 ? (
            <span className='text-muted-foreground'>无（纯读任务，不需要写回）</span>
          ) : (
            <span className='space-x-3'>
              {writebacks.map((writeback, index) => (
                <span key={`${writeback.target}-${index}`} className='font-mono text-xs'>
                  {writeback.target} · {String(writeback.payload_digest ?? '').slice(0, 12)}
                </span>
              ))}
            </span>
          )}
        </Row>
      </CardContent>
    </Card>
  )
}
