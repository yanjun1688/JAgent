import { useMemo, useState } from 'react'
import { useNavigate } from '@tanstack/react-router'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { toast } from 'sonner'
import {
  BarChart3,
  ChevronLeft,
  ChevronRight,
  Play,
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
  Pie,
  PieChart,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from 'recharts'
import { api, type AnalyticsActivityResponse } from '@/lib/jagent'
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

type TrendPoint = AnalyticsActivityResponse['trend'][number]
type CandleMetric = 'duration_ms' | 'tokens'

interface CandlePoint {
  label: string
  open: number
  high: number
  low: number
  close: number
  ma5: number
  count: number
  isUp: boolean
  range: [number, number]
}

function buildCandles(
  trend: TrendPoint[],
  metric: CandleMetric
): CandlePoint[] {
  if (!trend.length) return []
  const bucketSize = trend.length > 8 ? 3 : 1
  const raw: Omit<CandlePoint, 'ma5'>[] = []

  for (let i = 0; i < trend.length; i += bucketSize) {
    const slice = trend.slice(i, i + bucketSize)
    const vals = slice.map((p) => Number(p[metric] ?? 0))
    const open =
      bucketSize === 1 && i > 0
        ? Number(trend[i - 1][metric] ?? vals[0])
        : vals[0]
    const close = vals[vals.length - 1]
    const high = Math.max(open, close, ...vals)
    const low = Math.min(open, close, ...vals)
    const label =
      slice.length > 1
        ? `${slice[0].label}~${slice[slice.length - 1].label}`
        : slice[0].label
    raw.push({
      label,
      open,
      high,
      low,
      close,
      count: slice.length,
      isUp: close >= open,
      range: [low, high],
    })
  }

  return raw.map((c, idx) => {
    const win = raw.slice(Math.max(0, idx - 4), idx + 1)
    const ma5 = Math.round(win.reduce((acc, x) => acc + x.close, 0) / win.length)
    return { ...c, ma5 }
  })
}

interface CandlestickShapeProps {
  x?: number
  y?: number
  width?: number
  height?: number
  payload?: CandlePoint
}

function CandlestickShape(props: CandlestickShapeProps) {
  const { x = 0, y = 0, width = 0, height = 0, payload } = props
  if (!payload || width <= 0) return null
  const { open, high, low, close, isUp } = payload
  const color = isUp ? '#ef4444' : '#10b981'
  const cx = x + width / 2
  const span = high - low

  let openY = y
  let closeY = y
  if (span > 0 && height > 0) {
    openY = y + ((high - open) / span) * height
    closeY = y + ((high - close) / span) * height
  }

  const bodyTop = Math.min(openY, closeY)
  const bodyHeight = Math.max(2, Math.abs(closeY - openY))
  const bodyWidth = Math.max(4, Math.min(18, width * 0.65))
  const bodyX = cx - bodyWidth / 2

  return (
    <g>
      <line
        x1={cx}
        x2={cx}
        y1={y}
        y2={y + Math.max(2, height)}
        stroke={color}
        strokeWidth={1.5}
      />
      <rect
        x={bodyX}
        y={bodyTop}
        width={bodyWidth}
        height={bodyHeight}
        fill={color}
        rx={1}
      />
    </g>
  )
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

function KLineTooltip({
  active,
  payload,
  metric,
}: {
  active?: boolean
  payload?: ReadonlyArray<{ payload?: CandlePoint }>
  metric: CandleMetric
}) {
  if (!active || !payload?.length || !payload[0]?.payload) return null
  const c = payload[0].payload
  const fmt = metric === 'duration_ms' ? fmtDuration : fmtTokens
  return (
    <div className='rounded-md border bg-popover px-3 py-2 text-xs text-popover-foreground shadow-md'>
      <div className='mb-1 font-medium'>
        {c.label}（{c.count} 条样本）
      </div>
      <div className='grid grid-cols-2 gap-x-4 gap-y-0.5 tabular-nums'>
        <span className='text-muted-foreground'>开 (O)</span>
        <span>{fmt(c.open)}</span>
        <span className='text-muted-foreground'>高 (H)</span>
        <span>{fmt(c.high)}</span>
        <span className='text-muted-foreground'>低 (L)</span>
        <span>{fmt(c.low)}</span>
        <span className='text-muted-foreground'>收 (C)</span>
        <span className={c.isUp ? 'text-red-500' : 'text-emerald-500'}>
          {fmt(c.close)}
        </span>
        <span className='text-muted-foreground'>MA5</span>
        <span className='text-amber-500'>{fmt(c.ma5)}</span>
      </div>
    </div>
  )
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
  const [kMetric, setKMetric] = useState<CandleMetric>('duration_ms')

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

  const queryClient = useQueryClient()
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
    refetchInterval: (query) => (query.state.data?.active_run ? 2000 : false),
  })

  const runEvalMutation = useMutation({
    mutationFn: (mode: 'offline' | 'online') =>
      api.runEval(mode, mode === 'online'),
    onSuccess: (res) => {
      toast.success(
        `已启动${res.mode === 'online' ? '在线' : '离线'}评测 (${res.run_id})`
      )
      void queryClient.invalidateQueries({ queryKey: ['analytics-evals'] })
    },
    onError: (err) => {
      toast.error(String(err))
    },
  })

  const act = activityQuery.data
  const ev = evalsQuery.data

  const candles = useMemo(
    () => buildCandles(act?.trend ?? [], kMetric),
    [act?.trend, kMetric]
  )

  return (
    <>
      <AppHeader />

      <Main fluid className='space-y-4'>
        <div className='flex items-center justify-between'>
          <div>
            <h1 className='flex items-center gap-2 text-lg font-semibold'>
              <BarChart3 className='size-5 text-primary' />
              观测与评测中心
            </h1>
            <p className='text-xs text-muted-foreground'>
              真实运行（Jobs / Runs）与 Eval 评测体系的聚合分析、K 线趋势和分页检索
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
              <Card className='lg:col-span-2'>
                <CardHeader className='flex-row items-center justify-between space-y-0 pb-2'>
                  <CardTitle className='text-sm'>
                    运行波动 K 线图（OHLC + MA5）
                  </CardTitle>
                  <div className='flex items-center gap-1'>
                    <Button
                      size='sm'
                      className='h-7 px-2.5 text-xs'
                      variant={
                        kMetric === 'duration_ms' ? 'default' : 'outline'
                      }
                      onClick={() => setKMetric('duration_ms')}
                    >
                      耗时 K 线
                    </Button>
                    <Button
                      size='sm'
                      className='h-7 px-2.5 text-xs'
                      variant={kMetric === 'tokens' ? 'default' : 'outline'}
                      onClick={() => setKMetric('tokens')}
                    >
                      Token K 线
                    </Button>
                  </div>
                </CardHeader>
                <CardContent className='h-64'>
                  <ResponsiveContainer width='100%' height='100%'>
                    <ComposedChart data={candles}>
                      <CartesianGrid strokeDasharray='3 3' opacity={0.2} />
                      <XAxis dataKey='label' fontSize={10} />
                      <YAxis
                        fontSize={10}
                        tickFormatter={(v: number) =>
                          kMetric === 'duration_ms'
                            ? fmtDuration(v)
                            : fmtTokens(v)
                        }
                      />
                      <Tooltip
                        content={({ active, payload }) => (
                          <KLineTooltip
                            active={active}
                            payload={
                              payload as ReadonlyArray<{
                                payload?: CandlePoint
                              }>
                            }
                            metric={kMetric}
                          />
                        )}
                      />
                      <Bar
                        dataKey='range'
                        name={kMetric === 'duration_ms' ? '耗时区间' : 'Token区间'}
                        shape={<CandlestickShape />}
                        isAnimationActive={false}
                      />
                      <Line
                        type='monotone'
                        dataKey='ma5'
                        name='MA5'
                        stroke='#f59e0b'
                        strokeWidth={1.8}
                        dot={false}
                      />
                    </ComposedChart>
                  </ResponsiveContainer>
                </CardContent>
              </Card>

              <Card>
                <CardHeader className='pb-2'>
                  <CardTitle className='text-sm'>状态分布</CardTitle>
                </CardHeader>
                <CardContent className='h-64'>
                  <ResponsiveContainer width='100%' height='100%'>
                    <PieChart>
                      <Pie
                        data={act?.status_distribution ?? []}
                        dataKey='count'
                        nameKey='status'
                        innerRadius={45}
                        outerRadius={75}
                        paddingAngle={3}
                      >
                        {(act?.status_distribution ?? []).map((entry) => (
                          <Cell
                            key={entry.status}
                            fill={STATUS_COLORS[entry.status] ?? '#64748b'}
                          />
                        ))}
                      </Pie>
                      <Tooltip />
                      <Legend wrapperStyle={{ fontSize: 11 }} />
                    </PieChart>
                  </ResponsiveContainer>
                </CardContent>
              </Card>
            </div>

            {(act?.failure_reasons?.length ?? 0) > 0 && (
              <Card>
                <CardHeader className='pb-2'>
                  <CardTitle className='text-sm'>
                    失败原因与 Replan Top 排行
                  </CardTitle>
                </CardHeader>
                <CardContent className='h-44'>
                  <ResponsiveContainer width='100%' height='100%'>
                    <BarChart
                      data={act?.failure_reasons ?? []}
                      layout='vertical'
                      margin={{ left: 16, right: 20 }}
                    >
                      <CartesianGrid strokeDasharray='3 3' opacity={0.2} />
                      <XAxis type='number' allowDecimals={false} fontSize={11} />
                      <YAxis
                        type='category'
                        dataKey='reason'
                        width={220}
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
            )}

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
            <div className='flex flex-wrap items-center justify-between gap-2 rounded-lg border bg-card px-4 py-2.5'>
              <div className='flex items-center gap-2 text-xs text-muted-foreground'>
                {ev?.active_run ? (
                  <Badge variant='secondary' className='animate-pulse'>
                    正在运行 {ev.active_run.mode} 评测 ({ev.active_run.run_id})…
                  </Badge>
                ) : (
                  <span>
                    支持一键触发离线回归（零消耗）或在线真实 LLM 评测并刷新基线
                  </span>
                )}
              </div>
              <div className='flex items-center gap-2'>
                <Button
                  size='sm'
                  variant='outline'
                  disabled={Boolean(ev?.active_run) || runEvalMutation.isPending}
                  onClick={() => runEvalMutation.mutate('offline')}
                >
                  <Play className='size-3.5' />
                  运行离线评测
                </Button>
                <Button
                  size='sm'
                  disabled={Boolean(ev?.active_run) || runEvalMutation.isPending}
                  onClick={() => runEvalMutation.mutate('online')}
                >
                  <Play className='size-3.5' />
                  运行在线评测
                </Button>
              </div>
            </div>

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

            <div className='grid gap-4 lg:grid-cols-3'>
              <Card className='lg:col-span-2'>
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
                    <PieChart>
                      <Pie
                        data={ev?.status_distribution ?? []}
                        dataKey='count'
                        nameKey='status'
                        innerRadius={45}
                        outerRadius={75}
                        paddingAngle={3}
                      >
                        {(ev?.status_distribution ?? []).map((entry) => (
                          <Cell
                            key={entry.status}
                            fill={STATUS_COLORS[entry.status] ?? '#64748b'}
                          />
                        ))}
                      </Pie>
                      <Tooltip />
                      <Legend wrapperStyle={{ fontSize: 11 }} />
                    </PieChart>
                  </ResponsiveContainer>
                </CardContent>
              </Card>
            </div>

            {ev?.history && ev.history.length > 0 ? (
              <Card>
                <CardHeader className='pb-2'>
                  <CardTitle className='text-sm'>
                    评测历史趋势对比（最近 {ev.history.length} 次）
                  </CardTitle>
                </CardHeader>
                <CardContent>
                  <Table>
                    <TableHeader>
                      <TableRow>
                        <TableHead>运行 ID</TableHead>
                        <TableHead>模式</TableHead>
                        <TableHead>模型</TableHead>
                        <TableHead>通过率</TableHead>
                        <TableHead>P50 / P95</TableHead>
                        <TableHead>总 Token</TableHead>
                        <TableHead>时间</TableHead>
                      </TableRow>
                    </TableHeader>
                    <TableBody>
                      {ev.history.map((item) => (
                        <TableRow key={item.run_id}>
                          <TableCell className='font-mono text-xs'>
                            {item.run_id}
                          </TableCell>
                          <TableCell className='text-xs'>{item.mode}</TableCell>
                          <TableCell className='text-xs'>
                            {item.model}
                          </TableCell>
                          <TableCell className='text-xs font-medium'>
                            {item.passed}/{item.total} (
                            {(item.pass_rate * 100).toFixed(1)}%)
                          </TableCell>
                          <TableCell className='text-xs'>
                            {fmtDuration(item.p50_ms)} /{' '}
                            {fmtDuration(item.p95_ms)}
                          </TableCell>
                          <TableCell className='text-xs'>
                            {item.total_tokens_in + item.total_tokens_out}
                          </TableCell>
                          <TableCell className='text-xs text-muted-foreground'>
                            {item.timestamp || '-'}
                          </TableCell>
                        </TableRow>
                      ))}
                    </TableBody>
                  </Table>
                </CardContent>
              </Card>
            ) : null}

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
