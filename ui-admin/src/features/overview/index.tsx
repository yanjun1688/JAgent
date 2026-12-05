import { Link } from '@tanstack/react-router'
import { useQuery } from '@tanstack/react-query'
import {
  ArrowRight,
  CircleCheck,
  ListTodo,
  PlayCircle,
  Plus,
  Server,
  ShieldAlert,
  Target,
} from 'lucide-react'
import { api } from '@/lib/jagent'
import { formatPercent, statusLabel } from '@/lib/format'
import { AppHeader } from '@/components/layout/app-header'
import { Main } from '@/components/layout/main'
import { PageHeader } from '@/components/page-header'
import { StatusBadge } from '@/components/status-badge'
import { EmptyState } from '@/components/empty-state'
import { ErrorState } from '@/components/error-state'
import { Button } from '@/components/ui/button'
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from '@/components/ui/card'
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from '@/components/ui/table'

export function Overview() {
  const runs = useQuery({
    queryKey: ['runs', 50],
    queryFn: () => api.listRuns(50),
    refetchInterval: 5000,
  })
  const sessions = useQuery({
    queryKey: ['sessions'],
    queryFn: () => api.listSessions(),
    refetchInterval: 15000,
  })
  const standards = useQuery({
    queryKey: ['standards'],
    queryFn: () => api.listStandards(),
    staleTime: 30_000,
  })
  const environments = useQuery({
    queryKey: ['environments'],
    queryFn: () => api.listEnvironments(),
    staleTime: 30_000,
  })
  const metrics = useQuery({
    queryKey: ['metrics'],
    queryFn: () => api.sessionMetrics(),
    refetchInterval: 15000,
  })

  const error = runs.error ?? sessions.error ?? standards.error ?? environments.error
  const recent = runs.data?.runs ?? []
  const pending = recent.filter(
    (row) => row.status === 'waiting_human' || row.status === 'running',
  ).length
  const active = environments.data?.environments.find(
    (row) => row.env_id === environments.data?.active,
  )
  const counts = recent.reduce<Record<string, number>>((acc, row) => {
    acc[row.status] = (acc[row.status] ?? 0) + 1
    return acc
  }, {})

  if (error) {
    return (
      <>
        <AppHeader />
        <Main>
          <ErrorState
            message={error instanceof Error ? error.message : '无法连接本地服务。'}
            onRetry={() => {
              void runs.refetch()
              void sessions.refetch()
            }}
          />
        </Main>
      </>
    )
  }

  return (
    <>
      <AppHeader />
      <Main fluid className='flex flex-1 flex-col gap-6'>
        <PageHeader
          title='总览'
          description='当前工作区的运行、任务、标准与环境状态。'
          actions={
            <Button asChild>
              <Link to='/tasks/create'>
                <Plus className='size-4' />
                新建任务
              </Link>
            </Button>
          }
        />

        <div className='grid gap-4 sm:grid-cols-2 xl:grid-cols-4'>
          <StatCard
            title='运行'
            value={metrics.data?.runs ?? recent.length}
            hint={`最近 ${recent.length} 条记录`}
            icon={PlayCircle}
          />
          <StatCard
            title='完成率'
            value={formatPercent(metrics.data?.completion_rate)}
            hint={
              metrics.data
                ? `完成 ${metrics.data.verdicts.completed} / 失败 ${metrics.data.verdicts.failed}`
                : '暂无终态运行'
            }
            icon={CircleCheck}
          />
          <StatCard
            title='待处理'
            value={pending}
            hint='运行中或等待你确认'
            icon={ShieldAlert}
            accent={pending > 0}
          />
          <StatCard
            title='标准库'
            value={standards.data?.standards.filter((row) => row.status === 'ok').length ?? 0}
            hint='已启用的判定标准'
            icon={Target}
          />
        </div>

        <div className='grid gap-4 xl:grid-cols-[minmax(0,1fr)_360px]'>
          <Card>
            <CardHeader className='flex-row items-center justify-between'>
              <div>
                <CardTitle>最近运行</CardTitle>
                <CardDescription>按事件序号倒序；点开看结论与证据。</CardDescription>
              </div>
              <Button variant='ghost' size='sm' asChild>
                <Link to='/runs'>
                  全部
                  <ArrowRight className='size-4' />
                </Link>
              </Button>
            </CardHeader>
            <CardContent>
              {runs.isPending ? (
                <p className='py-8 text-center text-sm text-muted-foreground'>读取中…</p>
              ) : recent.length === 0 ? (
                <EmptyState
                  title='还没有运行'
                  description='从一个任务开始：选好环境，说一句你要验收的目标。'
                  icon={ListTodo}
                  action={
                    <Button asChild size='sm'>
                      <Link to='/tasks/create'>新建任务</Link>
                    </Button>
                  }
                />
              ) : (
                <Table>
                  <TableHeader>
                    <TableRow>
                      <TableHead>运行</TableHead>
                      <TableHead>状态</TableHead>
                      <TableHead>摘要</TableHead>
                      <TableHead className='text-right'>更新</TableHead>
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {recent.slice(0, 8).map((row) => (
                      <TableRow key={row.run_id}>
                        <TableCell className='font-mono text-xs'>
                          <Link
                            to='/runs/$runId'
                            params={{ runId: row.run_id }}
                            className='hover:underline'
                          >
                            {row.run_id}
                          </Link>
                        </TableCell>
                        <TableCell>
                          <StatusBadge status={row.status} />
                        </TableCell>
                        <TableCell className='max-w-[360px] truncate text-sm text-muted-foreground'>
                          {row.summary || '—'}
                        </TableCell>
                        <TableCell className='text-right font-mono text-xs text-muted-foreground'>
                          #{row.updated_seq}
                        </TableCell>
                      </TableRow>
                    ))}
                  </TableBody>
                </Table>
              )}
            </CardContent>
          </Card>

          <div className='flex flex-col gap-4'>
            <Card>
              <CardHeader>
                <CardTitle>状态分布</CardTitle>
                <CardDescription>最近 {recent.length} 次运行</CardDescription>
              </CardHeader>
              <CardContent className='space-y-3'>
                {recent.length === 0 ? (
                  <p className='text-sm text-muted-foreground'>暂无数据。</p>
                ) : (
                  Object.entries(counts)
                    .sort((a, b) => b[1] - a[1])
                    .map(([status, count]) => (
                      <div key={status} className='space-y-1'>
                        <div className='flex items-center justify-between text-sm'>
                          <span>{statusLabel(status)}</span>
                          <span className='font-mono text-xs text-muted-foreground'>
                            {count}
                          </span>
                        </div>
                        <div className='h-1.5 overflow-hidden rounded-full bg-muted'>
                          <div
                            className='h-full rounded-full bg-primary'
                            style={{ width: `${(count / recent.length) * 100}%` }}
                          />
                        </div>
                      </div>
                    ))
                )}
              </CardContent>
            </Card>

            <Card>
              <CardHeader>
                <CardTitle>当前环境</CardTitle>
                <CardDescription>下一轮对话生效</CardDescription>
              </CardHeader>
              <CardContent className='space-y-3'>
                <div className='flex items-center gap-2 text-sm'>
                  <Server className='size-4 text-muted-foreground' />
                  <span className='truncate'>
                    {active ? active.name || active.env_id : '未绑定'}
                  </span>
                </div>
                {active ? (
                  <p className='break-all font-mono text-xs text-muted-foreground'>
                    {active.base_url}
                  </p>
                ) : null}
                <Button variant='outline' size='sm' className='w-full' asChild>
                  <Link to='/environments'>管理环境</Link>
                </Button>
              </CardContent>
            </Card>
          </div>
        </div>
      </Main>
    </>
  )
}

function StatCard({
  title,
  value,
  hint,
  icon: Icon,
  accent = false,
}: {
  title: string
  value: number | string
  hint: string
  icon: React.ComponentType<{ className?: string }>
  accent?: boolean
}) {
  return (
    <Card>
      <CardHeader className='flex flex-row items-center justify-between space-y-0 pb-2'>
        <CardTitle className='text-sm font-medium'>{title}</CardTitle>
        <Icon className={accent ? 'size-4 text-amber-500' : 'size-4 text-muted-foreground'} />
      </CardHeader>
      <CardContent>
        <div className='text-2xl font-bold'>{value}</div>
        <p className='text-xs text-muted-foreground'>{hint}</p>
      </CardContent>
    </Card>
  )
}
