import { useQuery } from '@tanstack/react-query'
import { Link } from '@tanstack/react-router'
import {
  Activity,
  ArrowRight,
  FlaskConical,
  LayoutGrid,
  MessageSquare,
  RefreshCw,
  ShieldAlert,
} from 'lucide-react'
import { api, friendlyErrorMessage } from '@/lib/jagent'
import { AppHeader } from '@/components/layout/app-header'
import { Main } from '@/components/layout/main'
import { UsageGuideCard } from '@/components/usage-guide-card'
import { Button } from '@/components/ui/button'
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from '@/components/ui/card'

export function WorkbenchPage() {
  const summaryQuery = useQuery({
    queryKey: ['workbench-summary'],
    queryFn: () => api.workbenchSummary(),
  })

  const d = summaryQuery.data
  const passRate =
    d?.activity?.pass_rate !== undefined
      ? `${(d.activity.pass_rate * 100).toFixed(1)}%`
      : '-'

  return (
    <>
      <AppHeader />
      <Main fluid className='space-y-4'>
        <div className='flex items-center justify-between'>
          <div>
            <h1 className='flex items-center gap-2 text-lg font-semibold'>
              <LayoutGrid className='size-5 text-primary' />
              工作台
            </h1>
            <p className='text-xs text-muted-foreground'>
              全业务聚合指标概览，点击卡片右下角入口直达对应列表查看明细
            </p>
          </div>
          <Button
            size='sm'
            variant='outline'
            onClick={() => void summaryQuery.refetch()}
          >
            <RefreshCw className='size-3.5' />
            刷新
          </Button>
        </div>

        <UsageGuideCard
          title='如何使用工作台'
          steps={[
            '工作台聚合展示 AI 对话、上下文管理、运维中心、API 验真与运行观测的核心指标。',
            '需要查看具体列表或执行操作时，点击各业务卡片的“进入列表”按钮直达对应页面。',
          ]}
          defaultOpen={false}
        />

        {summaryQuery.isError ? (
          <div className='flex items-center justify-between rounded-md border border-destructive/40 bg-destructive/5 px-3 py-2 text-xs text-destructive'>
            <span>
              加载工作台聚合数据失败：{friendlyErrorMessage(summaryQuery.error)}
            </span>
            <Button
              size='sm'
              variant='outline'
              onClick={() => void summaryQuery.refetch()}
            >
              重试
            </Button>
          </div>
        ) : null}

        <div className='grid grid-cols-1 gap-4 md:grid-cols-2'>
          <Card>
            <CardHeader className='pb-2'>
              <CardTitle className='flex items-center gap-2 text-sm'>
                <MessageSquare className='size-4 text-primary' />
                AI 对话与上下文
              </CardTitle>
              <CardDescription className='text-xs'>
                自然语言会话、可用工具与上下文压缩统计
              </CardDescription>
            </CardHeader>
            <CardContent className='space-y-3'>
              <div className='grid grid-cols-3 gap-2 text-xs'>
                <div className='rounded-md bg-muted/40 p-2.5'>
                  <div className='text-muted-foreground'>对话会话</div>
                  <div className='mt-1 text-lg font-bold'>
                    {d?.copilot.sessions_count ?? 0}
                  </div>
                </div>
                <div className='rounded-md bg-muted/40 p-2.5'>
                  <div className='text-muted-foreground'>上下文会话</div>
                  <div className='mt-1 text-lg font-bold'>
                    {d?.context.sessions_count ?? 0}
                  </div>
                </div>
                <div className='rounded-md bg-muted/40 p-2.5'>
                  <div className='text-muted-foreground'>历史压缩</div>
                  <div className='mt-1 text-lg font-bold'>
                    {d?.context.compactions_count ?? 0} 次
                  </div>
                </div>
              </div>
              <div className='flex items-center justify-between text-xs text-muted-foreground'>
                <span>
                  累计消息 {d?.copilot.messages_count ?? 0} · 估算 Tokens{' '}
                  {d?.context.total_tokens_est ?? 0}
                </span>
                <div className='flex gap-2'>
                  <Link
                    to='/'
                    className='inline-flex items-center gap-1 font-medium text-primary hover:underline'
                  >
                    进入对话 <ArrowRight className='size-3' />
                  </Link>
                  <Link
                    to='/analytics'
                    className='inline-flex items-center gap-1 font-medium text-primary hover:underline'
                  >
                    上下文详情 <ArrowRight className='size-3' />
                  </Link>
                </div>
              </div>
            </CardContent>
          </Card>

          <Card>
            <CardHeader className='pb-2'>
              <CardTitle className='flex items-center gap-2 text-sm'>
                <ShieldAlert className='size-4 text-primary' />
                运维中心
              </CardTitle>
              <CardDescription className='text-xs'>
                纳管服务、待审批变更与活跃故障汇总
              </CardDescription>
            </CardHeader>
            <CardContent className='space-y-3'>
              <div className='grid grid-cols-3 gap-2 text-xs'>
                <div className='rounded-md bg-muted/40 p-2.5'>
                  <div className='text-muted-foreground'>纳管服务</div>
                  <div className='mt-1 text-lg font-bold'>
                    {d?.ops.services_total ?? 0}
                  </div>
                </div>
                <div className='rounded-md bg-muted/40 p-2.5'>
                  <div className='text-muted-foreground'>待审批</div>
                  <div className='mt-1 text-lg font-bold'>
                    {d?.ops.pending_approvals_count ?? 0}
                  </div>
                </div>
                <div className='rounded-md bg-muted/40 p-2.5'>
                  <div className='text-muted-foreground'>活跃故障</div>
                  <div className='mt-1 text-lg font-bold'>
                    {d?.ops.active_incidents_count ?? 0}
                  </div>
                </div>
              </div>
              <div className='flex items-center justify-between text-xs text-muted-foreground'>
                <span>累计运维执行 {d?.ops.executions_total ?? 0} 次</span>
                <Link
                  to='/ops'
                  className='inline-flex items-center gap-1 font-medium text-primary hover:underline'
                >
                  进入运维列表 <ArrowRight className='size-3' />
                </Link>
              </div>
            </CardContent>
          </Card>

          <Card>
            <CardHeader className='pb-2'>
              <CardTitle className='flex items-center gap-2 text-sm'>
                <FlaskConical className='size-4 text-primary' />
                API 验真
              </CardTitle>
              <CardDescription className='text-xs'>
                OpenAPI 测试项目、接口数与测试运行汇总
              </CardDescription>
            </CardHeader>
            <CardContent className='space-y-3'>
              <div className='grid grid-cols-3 gap-2 text-xs'>
                <div className='rounded-md bg-muted/40 p-2.5'>
                  <div className='text-muted-foreground'>测试项目</div>
                  <div className='mt-1 text-lg font-bold'>
                    {d?.api_studio.projects_count ?? 0}
                  </div>
                </div>
                <div className='rounded-md bg-muted/40 p-2.5'>
                  <div className='text-muted-foreground'>已导入接口</div>
                  <div className='mt-1 text-lg font-bold'>
                    {d?.api_studio.operations_count ?? 0}
                  </div>
                </div>
                <div className='rounded-md bg-muted/40 p-2.5'>
                  <div className='text-muted-foreground'>运行次数</div>
                  <div className='mt-1 text-lg font-bold'>
                    {d?.api_studio.runs_count ?? 0}
                  </div>
                </div>
              </div>
              <div className='flex items-center justify-between text-xs text-muted-foreground'>
                <span>支持合规审计、4 维用例生成与审批门禁</span>
                <Link
                  to='/api-studio'
                  className='inline-flex items-center gap-1 font-medium text-primary hover:underline'
                >
                  进入项目列表 <ArrowRight className='size-3' />
                </Link>
              </div>
            </CardContent>
          </Card>

          <Card>
            <CardHeader className='pb-2'>
              <CardTitle className='flex items-center gap-2 text-sm'>
                <Activity className='size-4 text-primary' />
                运行观测与评测
              </CardTitle>
              <CardDescription className='text-xs'>
                全量运行账本、完成率与 Token 消耗聚合
              </CardDescription>
            </CardHeader>
            <CardContent className='space-y-3'>
              <div className='grid grid-cols-3 gap-2 text-xs'>
                <div className='rounded-md bg-muted/40 p-2.5'>
                  <div className='text-muted-foreground'>累计运行</div>
                  <div className='mt-1 text-lg font-bold'>
                    {d?.activity?.total ?? 0}
                  </div>
                </div>
                <div className='rounded-md bg-muted/40 p-2.5'>
                  <div className='text-muted-foreground'>完成率</div>
                  <div className='mt-1 text-lg font-bold'>{passRate}</div>
                </div>
                <div className='rounded-md bg-muted/40 p-2.5'>
                  <div className='text-muted-foreground'>失败数</div>
                  <div className='mt-1 text-lg font-bold'>
                    {d?.activity?.failed ?? 0}
                  </div>
                </div>
              </div>
              <div className='flex items-center justify-between text-xs text-muted-foreground'>
                <span>
                  成功 {d?.activity?.completed ?? 0} 次 · 已接入全链路审计
                </span>
                <div className='flex gap-2'>
                  <Link
                    to='/runs'
                    className='inline-flex items-center gap-1 font-medium text-primary hover:underline'
                  >
                    执行记录 <ArrowRight className='size-3' />
                  </Link>
                  <Link
                    to='/analytics'
                    className='inline-flex items-center gap-1 font-medium text-primary hover:underline'
                  >
                    观测分析 <ArrowRight className='size-3' />
                  </Link>
                </div>
              </div>
            </CardContent>
          </Card>
        </div>
      </Main>
    </>
  )
}
