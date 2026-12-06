import { useMemo, useState } from 'react'
import { Link } from '@tanstack/react-router'
import { useQuery } from '@tanstack/react-query'
import { CheckCircle2, ListChecks } from 'lucide-react'
import { api, type VerdictOutcome } from '@/lib/jagent'
import { outcomeLabel, subjectTitle, summarizeRollup } from '@/lib/verdicts'
import { ExecutionRecords } from './records'
import { AppHeader } from '@/components/layout/app-header'
import { Main } from '@/components/layout/main'
import { PageHeader } from '@/components/page-header'
import { EmptyState } from '@/components/empty-state'
import { ErrorState } from '@/components/error-state'
import { VerdictBadge } from '@/components/verdict-badge'
import { VerdictTable } from '@/components/verdict-table'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card'
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs'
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

const OUTCOME_OPTIONS: Array<{ value: 'all' | VerdictOutcome; label: string }> = [
  { value: 'all', label: '全部结论' },
  { value: 'pass', label: '过' },
  { value: 'fail', label: '不过' },
  { value: 'undecidable', label: '判不了' },
]

export function Verdicts() {
  const [outcome, setOutcome] = useState<'all' | VerdictOutcome>('all')
  const [envId, setEnvId] = useState('')

  const environments = useQuery({
    queryKey: ['environments'],
    queryFn: () => api.listEnvironments(),
    staleTime: 30_000,
  })
  const verdicts = useQuery({
    queryKey: ['verdicts', envId],
    queryFn: () => api.verdicts({ envId: envId || undefined }),
    refetchInterval: 15_000,
  })

  const data = verdicts.data
  const summary = summarizeRollup(data?.rollup)
  const items = useMemo(
    () => (data?.items ?? []).filter((item) => outcome === 'all' || item.outcome === outcome),
    [data, outcome],
  )
  const groups = data?.rollup.groups ?? []
  const envs = environments.data?.environments ?? []

  return (
    <>
      <AppHeader />
      <Main fluid className='flex flex-1 flex-col gap-6'>
        <PageHeader
          title='验收结论'
          description='每条检查项给一个结论：过 / 不过 / 判不了。执行完成不等于通过；没有声明期望，就是判不了。'
        />

        <Tabs defaultValue='conclusion' className='flex flex-col gap-4'>
          <TabsList className='w-fit'>
            <TabsTrigger value='conclusion'>结论</TabsTrigger>
            <TabsTrigger value='records'>记录</TabsTrigger>
          </TabsList>

          <TabsContent value='conclusion' className='space-y-4'>
        <div className='grid gap-4 sm:grid-cols-2 xl:grid-cols-4'>
          <StatCard title='期望' value={data?.rollup.total ?? 0} hint='声明了多少条期望' />
          <StatCard title='过' value={data?.rollup.pass ?? 0} hint='证据上成立' />
          <StatCard title='不过' value={data?.rollup.fail ?? 0} hint='证据上不成立' />
          <StatCard title='判不了' value={data?.rollup.undecidable ?? 0} hint='缺证据，可人工签字' />
        </div>

        <div className='flex flex-wrap items-center gap-2'>
          <Select value={outcome} onValueChange={(value) => setOutcome(value as 'all' | VerdictOutcome)}>
            <SelectTrigger className='h-8 w-40'>
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              {OUTCOME_OPTIONS.map((option) => (
                <SelectItem key={option.value} value={option.value}>
                  {option.label}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
          <Select value={envId || 'all'} onValueChange={(value) => setEnvId(value === 'all' ? '' : value)}>
            <SelectTrigger className='h-8 w-52'>
              <SelectValue placeholder='全部环境' />
            </SelectTrigger>
            <SelectContent>
              <SelectItem value='all'>全部环境</SelectItem>
              {envs.map((env) => (
                <SelectItem key={env.env_id} value={env.env_id}>
                  {env.name || env.env_id}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
          <span className='text-xs text-muted-foreground'>{summary.detail}</span>
        </div>

        {verdicts.error ? (
          <ErrorState message={String(verdicts.error)} onRetry={() => void verdicts.refetch()} />
        ) : verdicts.isPending ? (
          <p className='text-sm text-muted-foreground'>读取结论中…</p>
        ) : items.length === 0 ? (
          <EmptyState
            title={data?.rollup.total ? '这个筛选下没有结论' : '还没有结论'}
            description={
              data?.rollup.total
                ? '换一个结论筛选，或清除环境过滤。'
                : '跑一次执行，或在测试计划里声明断言。没有声明期望时，这里会显示判不了。'
            }
            icon={ListChecks}
            action={
              data?.rollup.total ? undefined : (
                <div className='flex flex-wrap justify-center gap-2'>
                  <Button size='sm' asChild>
                    <Link to='/plans'>去生成检查项</Link>
                  </Button>
                  <Button size='sm' variant='outline' asChild>
                    <Link to='/tasks/create'>直接对话</Link>
                  </Button>
                </div>
              )
            }
          />
        ) : (
          <VerdictTable items={items} />
        )}

        {groups.length > 1 ? (
          <Card>
            <CardHeader>
              <CardTitle className='flex items-center gap-2 text-base'>
                <CheckCircle2 className='size-4 text-muted-foreground' />
                按对象汇总
              </CardTitle>
            </CardHeader>
            <CardContent>
              <Table>
                <TableHeader>
                  <TableRow>
                    <TableHead>对象</TableHead>
                    <TableHead>结论</TableHead>
                    <TableHead className='text-right'>期望</TableHead>
                    <TableHead className='text-right'>过</TableHead>
                    <TableHead className='text-right'>不过</TableHead>
                    <TableHead className='text-right'>判不了</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {groups.map((group) => (
                    <TableRow key={group.key}>
                      <TableCell className='font-mono text-xs'>{subjectTitle(group.subject)}</TableCell>
                      <TableCell>
                        <VerdictBadge outcome={group.outcome} />
                      </TableCell>
                      <TableCell className='text-right font-mono text-xs'>{group.total}</TableCell>
                      <TableCell className='text-right font-mono text-xs'>{group.pass}</TableCell>
                      <TableCell className='text-right font-mono text-xs'>{group.fail}</TableCell>
                      <TableCell className='text-right font-mono text-xs'>{group.undecidable}</TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
            </CardContent>
          </Card>
        ) : null}

        {data && data.items.length > 0 ? (
          <p className='text-xs text-muted-foreground'>
            汇总：{outcomeLabel(data.rollup.outcome)} · 共 {data.rollup.total} 条
            {data.truncated > 0 ? `（列表已截断，隐藏 ${data.truncated} 条）` : ''}
          </p>
        ) : null}
          </TabsContent>

          <TabsContent value='records'>
            <ExecutionRecords />
          </TabsContent>
        </Tabs>
      </Main>
    </>
  )
}

function StatCard({ title, value, hint }: { title: string; value: number; hint: string }) {
  return (
    <Card>
      <CardHeader className='space-y-0 pb-2'>
        <CardTitle className='text-sm font-medium'>{title}</CardTitle>
      </CardHeader>
      <CardContent>
        <div className='text-2xl font-bold'>{value}</div>
        <p className='text-xs text-muted-foreground'>{hint}</p>
      </CardContent>
    </Card>
  )
}
