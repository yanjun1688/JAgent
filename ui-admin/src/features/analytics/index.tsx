import { useState } from 'react'
import { useNavigate } from '@tanstack/react-router'
import { useQuery } from '@tanstack/react-query'
import {
  BarChart3,
  ChevronLeft,
  ChevronRight,
  RefreshCw,
  Search,
} from 'lucide-react'
import {
  Bar,
  BarChart,
  CartesianGrid,
  Cell,
  ComposedChart,
  Legend,
  Line,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from 'recharts'
import { api } from '@/lib/jagent'
import { AppHeader } from '@/components/layout/app-header'
import { Main } from '@/components/layout/main'
import { StatusBadge } from '@/components/status-badge'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card'
import { Input } from '@/components/ui/input'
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
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs'

const STATUS_COLORS: Record<string, string> = {
  completed: '#10b981',
  passed: '#10b981',
  failed: '#ef4444',
  blocked: '#f59e0b',
  waiting_human: '#3b82f6',
  cancelled: '#6b7280',
  active: '#8b5cf6',
  unrun: '#94a3b8',
}

function fmtDuration(ms: number) {
  if (!ms) return '0 ms'
  return ms >= 1000 ? `${(ms / 1000).toFixed(1)} s` : `${ms} ms`
}

function fmtTokens(n: number) {
  if (n >= 1_000_000) return `${(n / 1_000_000).toFixed(2)}M`
  if (n >= 1000) return `${(n / 1000).toFixed(1)}k`
  return String(n)
}

function PaginationBar({
  page,
  totalPages,
  total,
  onPageChange,
}: {
  page: number
  totalPages: number
  total: number
  onPageChange: (next: number) => void
}) {
  return (
    <div className='flex items-center justify-between pt-3 text-xs text-muted-foreground'>
      <span>
        第 {page} / {totalPages} 页 · 共 {total} 条
      </span>
      <div className='flex items-center gap-2'>
        <Button
          variant='outline'
          size='sm'
          disabled={page <= 1}
          onClick={() => onPageChange(page - 1)}
        >
          <ChevronLeft className='size-3.5' />
          上一页
        </Button>
        <Button
          variant='outline'
          size='sm'
          disabled={page >= totalPages}
          onClick={() => onPageChange(page + 1)}
        >
          下一页
          <ChevronRight className='size-3.5' />
        </Button>
      </div>
    </div>
  )
}

export function AnalyticsPage() {
  const navigate = useNavigate()
  const [tab, setTab] = useState<'activity' | 'evals'>('activity')

  // Tab 1: 真实运行过滤与分页状态
  const [actQ, setActQ] = useState('')
  const [actKind, setActKind] = useState('all')
  const [actStatus, setActStatus] = useState('all')
  const [actPage, setActPage] = useState(1)
  const [actSize, setActSize] = useState(20)

  // Tab 2: Eval 评测过滤与分页状态
  const [evalQ, setEvalQ] = useState('')
  const [evalCategory, setEvalCategory] = useState('all')
  const [evalMode, setEvalMode] = useState('all')
  const [evalStatus, setEvalStatus] = useState('all')
  const [evalPage, setEvalPage] = useState(1)
  const [evalSize, setEvalSize] = useState(20)

  const activityQuery = useQuery({
    queryKey: [
      'analytics-activity',
      actQ,
      actKind,
      actStatus,
      actPage,
      actSize,
    ],
    queryFn: () =>
      api.analyticsActivity({
        q: actQ.trim(),
        kind: actKind,
        status: actStatus === 'all' ? '' : actStatus,
        page: actPage,
        page_size: actSize,
      }),
  })

  const evalsQuery = useQuery({
    queryKey: [
      'analytics-evals',
      evalQ,
      evalCategory,
      evalMode,
      evalStatus,
      evalPage,
      evalSize,
    ],
    queryFn: () =>
      api.analyticsEvals({
        q: evalQ.trim(),
        category: evalCategory === 'all' ? '' : evalCategory,
        mode: evalMode,
        status: evalStatus,
        page: evalPage,
        page_size: evalSize,
      }),
  })

  const act = activityQuery.data
  const ev = evalsQuery.data

  return (
    <>
      <AppHeader />

      <Main className='space-y-4'>
        <div className='flex items-center justify-between'>
          <div>
            <h1 className='flex items-center gap-2 text-lg font-semibold'>
              <BarChart3 className='size-5 text-primary' />
              观测与评测中心
            </h1>
            <p className='text-xs text-muted-foreground'>
              真实运行（Jobs / Runs）与 Eval 评测体系的聚合分析、图表趋势和分页检索
            </p>
          </div>
          <Button
            variant='outline'
            size='sm'
            onClick={() => {
              if (tab === 'activity') activityQuery.refetch()
              else evalsQuery.refetch()
            }}
          >
            <RefreshCw className='size-3.5' />
            刷新
          </Button>
        </div>

        <Tabs
          value={tab}
          onValueChange={(v) => setTab(v as 'activity' | 'evals')}
        >
          <TabsList>
            <TabsTrigger value='activity'>
              真实运行（Jobs / Runs）
            </TabsTrigger>
            <TabsTrigger value='evals'>评测体系（Eval）</TabsTrigger>
          </TabsList>

          {/* ======================== Tab 1: 真实运行 ======================== */}
          <TabsContent value='activity' className='space-y-4 pt-2'>
            <div className='grid gap-3 sm:grid-cols-2 lg:grid-cols-4'>
              <Card>
                <CardHeader className='pb-1'>
                  <CardTitle className='text-xs text-muted-foreground'>
                    筛选命中的记录
                  </CardTitle>
                </CardHeader>
                <CardContent className='text-2xl font-bold'>
                  {act?.summary.total ?? 0}
                </CardContent>
              </Card>
              <Card>
                <CardHeader className='pb-1'>
                  <CardTitle className='text-xs text-muted-foreground'>
                    完成率
                  </CardTitle>
                </CardHeader>
                <CardContent className='text-2xl font-bold'>
                  {act ? `${(act.summary.pass_rate * 100).toFixed(1)}%` : '0%'}
                </CardContent>
              </Card>
              <Card>
                <CardHeader className='pb-1'>
                  <CardTitle className='text-xs text-muted-foreground'>
                    累计 Token（入 / 出）
                  </CardTitle>
                </CardHeader>
                <CardContent className='text-2xl font-bold'>
                  {act
                    ? `${fmtTokens(act.summary.total_tokens_in)} / ${fmtTokens(act.summary.total_tokens_out)}`
                    : '0 / 0'}
                </CardContent>
              </Card>
              <Card>
                <CardHeader className='pb-1'>
                  <CardTitle className='text-xs text-muted-foreground'>
                    平均耗时 · Replan 次数
                  </CardTitle>
                </CardHeader>
                <CardContent className='text-2xl font-bold'>
                  {act
                    ? `${fmtDuration(act.summary.avg_duration_ms)} · ${act.summary.total_replans}`
                    : '0 ms · 0'}
                </CardContent>
              </Card>
            </div>

            <div className='grid gap-4 lg:grid-cols-3'>
              <Card>
                <CardHeader className='pb-2'>
                  <CardTitle className='text-sm'>状态分布</CardTitle>
                </CardHeader>
                <CardContent className='h-56'>
                  <ResponsiveContainer width='100%' height='100%'>
                    <BarChart data={act?.status_distribution ?? []}>
                      <CartesianGrid strokeDasharray='3 3' opacity={0.2} />
                      <XAxis dataKey='status' fontSize={11} />
                      <YAxis allowDecimals={false} fontSize={11} />
                      <Tooltip />
                      <Bar dataKey='count' name='数量' radius={[4, 4, 0, 0]}>
                        {(act?.status_distribution ?? []).map((entry) => (
                          <Cell
                            key={entry.status}
                            fill={STATUS_COLORS[entry.status] ?? '#64748b'}
                          />
                        ))}
                      </Bar>
                    </BarChart>
                  </ResponsiveContainer>
                </CardContent>
              </Card>

              <Card>
                <CardHeader className='pb-2'>
                  <CardTitle className='text-sm'>
                    耗时与 Token 消耗趋势（最近 30 条）
                  </CardTitle>
                </CardHeader>
                <CardContent className='h-56'>
                  <ResponsiveContainer width='100%' height='100%'>
                    <ComposedChart data={act?.trend ?? []}>
                      <CartesianGrid strokeDasharray='3 3' opacity={0.2} />
                      <XAxis dataKey='label' fontSize={10} />
                      <YAxis yAxisId='left' fontSize={10} />
                      <YAxis
                        yAxisId='right'
                        orientation='right'
                        fontSize={10}
                      />
                      <Tooltip />
                      <Legend wrapperStyle={{ fontSize: 11 }} />
                      <Bar
                        yAxisId='left'
                        dataKey='duration_ms'
                        name='耗时(ms)'
                        fill='#3b82f6'
                        radius={[3, 3, 0, 0]}
                      />
                      <Line
                        yAxisId='right'
                        type='monotone'
                        dataKey='tokens'
                        name='总 Token'
                        stroke='#f59e0b'
                        strokeWidth={2}
                        dot={false}
                      />
                    </ComposedChart>
                  </ResponsiveContainer>
                </CardContent>
              </Card>

              <Card>
                <CardHeader className='pb-2'>
                  <CardTitle className='text-sm'>
                    失败原因与 Replan Top 排行
                  </CardTitle>
                </CardHeader>
                <CardContent className='h-56'>
                  <ResponsiveContainer width='100%' height='100%'>
                    <BarChart
                      data={act?.failure_reasons ?? []}
                      layout='vertical'
                      margin={{ left: 12, right: 16 }}
                    >
                      <CartesianGrid strokeDasharray='3 3' opacity={0.2} />
                      <XAxis type='number' allowDecimals={false} fontSize={11} />
                      <YAxis
                        type='category'
                        dataKey='reason'
                        width={130}
                        fontSize={10}
                      />
                      <Tooltip />
                      <Bar
                        dataKey='count'
                        name='次数'
                        fill='#ef4444'
                        radius={[0, 4, 4, 0]}
                      />
                    </BarChart>
                  </ResponsiveContainer>
                </CardContent>
              </Card>
            </div>

            <Card>
              <CardHeader className='pb-3'>
                <div className='flex flex-wrap items-center gap-2'>
                  <div className='relative min-w-56 flex-1'>
                    <Search className='absolute top-2.5 left-2.5 size-4 text-muted-foreground' />
                    <Input
                      className='pl-8'
                      placeholder='搜索 ID、目标、工具或失败原因...'
                      value={actQ}
                      onChange={(e) => {
                        setActQ(e.target.value)
                        setActPage(1)
                      }}
                    />
                  </div>
                  <Select
                    value={actKind}
                    onValueChange={(v) => {
                      setActKind(v)
                      setActPage(1)
                    }}
                  >
                    <SelectTrigger className='w-32'>
                      <SelectValue />
                    </SelectTrigger>
                    <SelectContent>
                      <SelectItem value='all'>全部类型</SelectItem>
                      <SelectItem value='job'>多轮 Job</SelectItem>
                      <SelectItem value='run'>单次 Run</SelectItem>
                    </SelectContent>
                  </Select>
                  <Select
                    value={actStatus}
                    onValueChange={(v) => {
                      setActStatus(v)
                      setActPage(1)
                    }}
                  >
                    <SelectTrigger className='w-36'>
                      <SelectValue />
                    </SelectTrigger>
                    <SelectContent>
                      <SelectItem value='all'>全部状态</SelectItem>
                      <SelectItem value='completed'>completed</SelectItem>
                      <SelectItem value='failed'>failed</SelectItem>
                      <SelectItem value='blocked'>blocked</SelectItem>
                      <SelectItem value='waiting_human'>waiting_human</SelectItem>
                      <SelectItem value='cancelled'>cancelled</SelectItem>
                    </SelectContent>
                  </Select>
                  <Select
                    value={String(actSize)}
                    onValueChange={(v) => {
                      setActSize(Number(v))
                      setActPage(1)
                    }}
                  >
                    <SelectTrigger className='w-28'>
                      <SelectValue />
                    </SelectTrigger>
                    <SelectContent>
                      <SelectItem value='10'>10 条/页</SelectItem>
                      <SelectItem value='20'>20 条/页</SelectItem>
                      <SelectItem value='50'>50 条/页</SelectItem>
                    </SelectContent>
                  </Select>
                </div>
              </CardHeader>
              <CardContent>
                <Table>
                  <TableHeader>
                    <TableRow>
                      <TableHead>ID</TableHead>
                      <TableHead>类型</TableHead>
                      <TableHead>目标 / 标题</TableHead>
                      <TableHead>状态</TableHead>
                      <TableHead>耗时</TableHead>
                      <TableHead>Token</TableHead>
                      <TableHead>Replan</TableHead>
                      <TableHead>失败原因</TableHead>
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {(act?.items ?? []).map((row) => (
                      <TableRow
                        key={`${row.kind}-${row.id}`}
                        className='cursor-pointer'
                        onClick={() => navigate({ to: row.detail_path })}
                      >
                        <TableCell className='font-mono text-xs'>
                          {row.id}
                        </TableCell>
                        <TableCell>
                          <Badge variant='outline' className='text-[11px]'>
                            {row.kind === 'job'
                              ? `Job ${row.epochs_used}/${row.max_epochs}`
                              : 'Run'}
                          </Badge>
                        </TableCell>
                        <TableCell className='max-w-xs truncate text-xs'>
                          {row.title}
                        </TableCell>
                        <TableCell>
                          <StatusBadge status={row.status} />
                        </TableCell>
                        <TableCell className='text-xs'>
                          {fmtDuration(row.duration_ms)}
                        </TableCell>
                        <TableCell className='text-xs'>
                          {fmtTokens(row.tokens_in + row.tokens_out)}
                        </TableCell>
                        <TableCell className='text-xs'>{row.replans}</TableCell>
                        <TableCell className='max-w-56 truncate text-xs text-muted-foreground'>
                          {row.failure_reason || '-'}
                        </TableCell>
                      </TableRow>
                    ))}
                    {act && act.items.length === 0 && (
                      <TableRow>
                        <TableCell
                          colSpan={8}
                          className='py-8 text-center text-xs text-muted-foreground'
                        >
                          暂无匹配的运行记录
                        </TableCell>
                      </TableRow>
                    )}
                  </TableBody>
                </Table>
                <PaginationBar
                  page={act?.page ?? 1}
                  totalPages={act?.total_pages ?? 1}
                  total={act?.total ?? 0}
                  onPageChange={setActPage}
                />
              </CardContent>
            </Card>
          </TabsContent>

          {/* ======================== Tab 2: 评测体系 ======================== */}
          <TabsContent value='evals' className='space-y-4 pt-2'>
            <div className='grid gap-3 sm:grid-cols-2 lg:grid-cols-4'>
              <Card>
                <CardHeader className='pb-1'>
                  <CardTitle className='text-xs text-muted-foreground'>
                    Eval 用例总数
                  </CardTitle>
                </CardHeader>
                <CardContent className='text-2xl font-bold'>
                  {ev?.summary.total_cases ?? 0}
                </CardContent>
              </Card>
              <Card>
                <CardHeader className='pb-1'>
                  <CardTitle className='text-xs text-muted-foreground'>
                    离线 / 在线用例
                  </CardTitle>
                </CardHeader>
                <CardContent className='text-2xl font-bold'>
                  {ev
                    ? `${ev.summary.offline_cases} / ${ev.summary.online_cases}`
                    : '0 / 0'}
                </CardContent>
              </Card>
              <Card>
                <CardHeader className='pb-1'>
                  <CardTitle className='text-xs text-muted-foreground'>
                    基线通过率（已跑基线）
                  </CardTitle>
                </CardHeader>
                <CardContent className='text-2xl font-bold'>
                  {ev
                    ? `${(ev.summary.baseline_pass_rate * 100).toFixed(1)}%`
                    : '0%'}
                </CardContent>
              </Card>
              <Card>
                <CardHeader className='pb-1'>
                  <CardTitle className='text-xs text-muted-foreground'>
                    基线模型 · P95 耗时
                  </CardTitle>
                </CardHeader>
                <CardContent className='truncate text-base font-semibold'>
                  {ev?.baseline_meta
                    ? `${ev.baseline_meta.model} · ${fmtDuration(ev.baseline_meta.p95_ms)}`
                    : '暂无基线文件'}
                </CardContent>
              </Card>
            </div>

            <div className='grid gap-4 lg:grid-cols-2'>
              <Card>
                <CardHeader className='pb-2'>
                  <CardTitle className='text-sm'>
                    Eval 分类覆盖与基线通过情况
                  </CardTitle>
                </CardHeader>
                <CardContent className='h-60'>
                  <ResponsiveContainer width='100%' height='100%'>
                    <BarChart data={ev?.by_category ?? []}>
                      <CartesianGrid strokeDasharray='3 3' opacity={0.2} />
                      <XAxis dataKey='category' fontSize={11} />
                      <YAxis allowDecimals={false} fontSize={11} />
                      <Tooltip />
                      <Legend wrapperStyle={{ fontSize: 11 }} />
                      <Bar
                        dataKey='passed'
                        name='通过'
                        stackId='a'
                        fill='#10b981'
                      />
                      <Bar
                        dataKey='failed'
                        name='失败'
                        stackId='a'
                        fill='#ef4444'
                      />
                      <Bar
                        dataKey='unrun'
                        name='新增待基线'
                        stackId='a'
                        fill='#94a3b8'
                      />
                    </BarChart>
                  </ResponsiveContainer>
                </CardContent>
              </Card>

              <Card>
                <CardHeader className='pb-2'>
                  <CardTitle className='text-sm'>基线状态分布</CardTitle>
                </CardHeader>
                <CardContent className='h-60'>
                  <ResponsiveContainer width='100%' height='100%'>
                    <BarChart data={ev?.status_distribution ?? []}>
                      <CartesianGrid strokeDasharray='3 3' opacity={0.2} />
                      <XAxis dataKey='status' fontSize={11} />
                      <YAxis allowDecimals={false} fontSize={11} />
                      <Tooltip />
                      <Bar dataKey='count' name='用例数' radius={[4, 4, 0, 0]}>
                        {(ev?.status_distribution ?? []).map((entry) => (
                          <Cell
                            key={entry.status}
                            fill={STATUS_COLORS[entry.status] ?? '#64748b'}
                          />
                        ))}
                      </Bar>
                    </BarChart>
                  </ResponsiveContainer>
                </CardContent>
              </Card>
            </div>

            <Card>
              <CardHeader className='pb-3'>
                <div className='flex flex-wrap items-center gap-2'>
                  <div className='relative min-w-56 flex-1'>
                    <Search className='absolute top-2.5 left-2.5 size-4 text-muted-foreground' />
                    <Input
                      className='pl-8'
                      placeholder='搜索用例 ID、Prompt 或标签...'
                      value={evalQ}
                      onChange={(e) => {
                        setEvalQ(e.target.value)
                        setEvalPage(1)
                      }}
                    />
                  </div>
                  <Select
                    value={evalCategory}
                    onValueChange={(v) => {
                      setEvalCategory(v)
                      setEvalPage(1)
                    }}
                  >
                    <SelectTrigger className='w-36'>
                      <SelectValue />
                    </SelectTrigger>
                    <SelectContent>
                      <SelectItem value='all'>全部分类</SelectItem>
                      {(ev?.categories ?? []).map((cat) => (
                        <SelectItem key={cat} value={cat}>
                          {cat}
                        </SelectItem>
                      ))}
                    </SelectContent>
                  </Select>
                  <Select
                    value={evalMode}
                    onValueChange={(v) => {
                      setEvalMode(v)
                      setEvalPage(1)
                    }}
                  >
                    <SelectTrigger className='w-28'>
                      <SelectValue />
                    </SelectTrigger>
                    <SelectContent>
                      <SelectItem value='all'>全部模式</SelectItem>
                      <SelectItem value='offline'>offline</SelectItem>
                      <SelectItem value='online'>online</SelectItem>
                    </SelectContent>
                  </Select>
                  <Select
                    value={evalStatus}
                    onValueChange={(v) => {
                      setEvalStatus(v)
                      setEvalPage(1)
                    }}
                  >
                    <SelectTrigger className='w-32'>
                      <SelectValue />
                    </SelectTrigger>
                    <SelectContent>
                      <SelectItem value='all'>全部基线</SelectItem>
                      <SelectItem value='passed'>passed</SelectItem>
                      <SelectItem value='failed'>failed</SelectItem>
                      <SelectItem value='unrun'>unrun</SelectItem>
                    </SelectContent>
                  </Select>
                  <Select
                    value={String(evalSize)}
                    onValueChange={(v) => {
                      setEvalSize(Number(v))
                      setEvalPage(1)
                    }}
                  >
                    <SelectTrigger className='w-28'>
                      <SelectValue />
                    </SelectTrigger>
                    <SelectContent>
                      <SelectItem value='10'>10 条/页</SelectItem>
                      <SelectItem value='20'>20 条/页</SelectItem>
                      <SelectItem value='50'>50 条/页</SelectItem>
                    </SelectContent>
                  </Select>
                </div>
              </CardHeader>
              <CardContent>
                <Table>
                  <TableHeader>
                    <TableRow>
                      <TableHead>用例 ID</TableHead>
                      <TableHead>分类</TableHead>
                      <TableHead>模式</TableHead>
                      <TableHead>Prompt</TableHead>
                      <TableHead>基线</TableHead>
                      <TableHead>耗时</TableHead>
                      <TableHead>Token</TableHead>
                      <TableHead>标签</TableHead>
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {(ev?.items ?? []).map((item) => (
                      <TableRow key={`${item.suite}-${item.id}`}>
                        <TableCell className='font-mono text-xs'>
                          {item.id}
                        </TableCell>
                        <TableCell>
                          <Badge variant='outline' className='text-[11px]'>
                            {item.category}
                          </Badge>
                        </TableCell>
                        <TableCell className='text-xs'>{item.mode}</TableCell>
                        <TableCell className='max-w-sm truncate text-xs'>
                          {item.prompt}
                        </TableCell>
                        <TableCell>
                          <Badge
                            variant={
                              item.baseline_status === 'passed'
                                ? 'default'
                                : item.baseline_status === 'failed'
                                  ? 'destructive'
                                  : 'secondary'
                            }
                            className='text-[11px]'
                          >
                            {item.baseline_status}
                          </Badge>
                        </TableCell>
                        <TableCell className='text-xs'>
                          {item.duration_ms ? fmtDuration(item.duration_ms) : '-'}
                        </TableCell>
                        <TableCell className='text-xs'>
                          {item.tokens_in + item.tokens_out > 0
                            ? fmtTokens(item.tokens_in + item.tokens_out)
                            : '-'}
                        </TableCell>
                        <TableCell className='max-w-44 truncate text-xs text-muted-foreground'>
                          {item.tags.join(', ')}
                        </TableCell>
                      </TableRow>
                    ))}
                    {ev && ev.items.length === 0 && (
                      <TableRow>
                        <TableCell
                          colSpan={8}
                          className='py-8 text-center text-xs text-muted-foreground'
                        >
                          暂无匹配的 Eval 用例
                        </TableCell>
                      </TableRow>
                    )}
                  </TableBody>
                </Table>
                <PaginationBar
                  page={ev?.page ?? 1}
                  totalPages={ev?.total_pages ?? 1}
                  total={ev?.total ?? 0}
                  onPageChange={setEvalPage}
                />
              </CardContent>
            </Card>
          </TabsContent>
        </Tabs>
      </Main>
    </>
  )
}
