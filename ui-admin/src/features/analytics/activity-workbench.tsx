import { useState } from 'react'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { toast } from 'sonner'
import {
  AlertTriangle,
  ChevronLeft,
  ChevronRight,
  ExternalLink,
  PlusCircle,
  Search,
} from 'lucide-react'
import {
  api,
  friendlyErrorMessage,
  type ActivityRow,
  type AnalyticsActivityResponse,
} from '@/lib/jagent'
import { useDeveloperMode } from '@/context/developer-mode-context'
import { DebugInfoBox } from '@/components/debug-info-box'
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
  Sheet,
  SheetContent,
  SheetDescription,
  SheetHeader,
  SheetTitle,
} from '@/components/ui/sheet'
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from '@/components/ui/table'

const STATUS_COLORS: Record<string, string> = {
  completed: '#10b981',
  failed: '#ef4444',
  blocked: '#f59e0b',
  waiting_human: '#3b82f6',
  needs_input: '#f59e0b',
  cancelled: '#6b7280',
  active: '#8b5cf6',
}

const STATUS_ZH: Record<string, string> = {
  completed: '已完成',
  failed: '失败',
  blocked: '受阻',
  waiting_human: '待人工确认',
  needs_input: '待补充输入',
  cancelled: '已取消',
  active: '运行中',
  running: '运行中',
}

function fmtDuration(ms: number): string {
  if (!ms) return '-'
  return ms >= 1000 ? `${(ms / 1000).toFixed(1)}s` : `${ms}ms`
}

function fmtTokens(n: number): string {
  if (!n) return '0'
  if (n >= 1_000_000) return `${(n / 1_000_000).toFixed(2)}M`
  if (n >= 1000) return `${(n / 1000).toFixed(1)}k`
  return String(n)
}

interface ActivityWorkbenchProps {
  act: AnalyticsActivityResponse | undefined
  actQ: string
  setActQ: (v: string) => void
  actKind: string
  setActKind: (v: string) => void
  actStatus: string
  setActStatus: (v: string) => void
  actPage: number
  setActPage: (v: number) => void
  actSize: number
  setActSize: (v: number) => void
  onNavigateDetail: (path: string) => void
}

export function ActivityWorkbench({
  act,
  actQ,
  setActQ,
  actKind,
  setActKind,
  actStatus,
  setActStatus,
  actPage,
  setActPage,
  actSize,
  setActSize,
  onNavigateDetail,
}: ActivityWorkbenchProps) {
  const { devMode } = useDeveloperMode()
  const queryClient = useQueryClient()
  const [trendMetric, setTrendMetric] = useState<'duration_ms' | 'tokens'>(
    'duration_ms'
  )
  const [selectedRow, setSelectedRow] = useState<ActivityRow | null>(null)
  const [promoteCategory, setPromoteCategory] = useState('flow')

  const promoteMutation = useMutation({
    mutationFn: (row: ActivityRow) =>
      api.promoteEvalCase({
        source_kind: row.kind,
        source_id: row.id,
        prompt: row.title,
        category: promoteCategory,
        expected_status: 'completed',
        must_use_tools: row.tools.slice(0, 3),
      }),
    onSuccess: () => {
      toast.success('已沉淀到「评测体系」，可在 Eval 页签查看并回归')
      void queryClient.invalidateQueries({ queryKey: ['analytics-evals'] })
    },
    onError: (err) => {
      toast.error(friendlyErrorMessage(err))
    },
  })

  const sum = act?.summary
  const pieData = (act?.status_distribution ?? []).map((entry) => ({
    ...entry,
    label: STATUS_ZH[entry.status] ?? entry.status,
  }))

  return (
    <div className='space-y-4 pt-2'>
      {/* ==================== 第一层：4 张人话健康度卡片 ==================== */}
      <div className='grid gap-3 sm:grid-cols-2 lg:grid-cols-4'>
        <Card>
          <CardHeader className='pb-1'>
            <CardTitle className='text-xs text-muted-foreground'>
              累计实战记录
            </CardTitle>
          </CardHeader>
          <CardContent>
            <div className='text-2xl font-bold'>{sum?.total ?? 0}</div>
            <p className='text-xs text-muted-foreground'>
              成功 {sum?.completed ?? 0} · 失败 {sum?.failed ?? 0} · 其他{' '}
              {(sum?.total ?? 0) - (sum?.completed ?? 0) - (sum?.failed ?? 0)}
            </p>
          </CardContent>
        </Card>
        <Card>
          <CardHeader className='pb-1'>
            <CardTitle className='text-xs text-muted-foreground'>
              真实任务完成率
            </CardTitle>
          </CardHeader>
          <CardContent>
            <div className='text-2xl font-bold'>
              {sum ? `${(sum.pass_rate * 100).toFixed(1)}%` : '0%'}
            </div>
            <p className='text-xs text-muted-foreground'>
              待确认 {sum?.waiting_human ?? 0} · 已取消 {sum?.cancelled ?? 0}
            </p>
          </CardContent>
        </Card>
        <Card>
          <CardHeader className='pb-1'>
            <CardTitle className='text-xs text-muted-foreground'>
              KV 缓存命中率 · Token
            </CardTitle>
          </CardHeader>
          <CardContent>
            <div className='text-2xl font-bold text-emerald-600'>
              {sum?.cache_hit_rate !== undefined
                ? `${(sum.cache_hit_rate * 100).toFixed(1)}%`
                : '-'}
            </div>
            <p className='text-xs text-muted-foreground'>
              入 {fmtTokens(sum?.total_tokens_in ?? 0)} / 出{' '}
              {fmtTokens(sum?.total_tokens_out ?? 0)}
            </p>
          </CardContent>
        </Card>
        <Card>
          <CardHeader className='pb-1'>
            <CardTitle className='text-xs text-muted-foreground'>
              平均耗时 · 重规划次数
            </CardTitle>
          </CardHeader>
          <CardContent>
            <div className='text-2xl font-bold'>
              {sum ? fmtDuration(sum.avg_duration_ms) : '-'}
            </div>
            <p className='text-xs text-muted-foreground'>
              累计 Replan {sum?.total_replans ?? 0} 次
            </p>
          </CardContent>
        </Card>
      </div>

      {/* ==================== 第二层：直观趋势图 + 状态分布 ==================== */}
      <div className='grid gap-4 lg:grid-cols-3'>
        <Card className='lg:col-span-2'>
          <CardHeader className='flex-row items-center justify-between space-y-0 pb-2'>
            <CardTitle className='text-sm'>
              最近 30 次运行趋势（绿=成功 / 红=失败 / 橙=受阻）
            </CardTitle>
            <div className='flex items-center gap-1'>
              <Button
                size='sm'
                className='h-7 px-2.5 text-xs'
                variant={trendMetric === 'duration_ms' ? 'default' : 'outline'}
                onClick={() => setTrendMetric('duration_ms')}
              >
                按耗时
              </Button>
              <Button
                size='sm'
                className='h-7 px-2.5 text-xs'
                variant={trendMetric === 'tokens' ? 'default' : 'outline'}
                onClick={() => setTrendMetric('tokens')}
              >
                按 Token
              </Button>
            </div>
          </CardHeader>
          <CardContent className='h-64'>
            {(() => {
              const trend = act?.trend ?? []
              if (trend.length === 0) {
                return (
                  <div className='flex h-full items-center justify-center text-xs text-muted-foreground'>
                    暂无趋势数据
                  </div>
                )
              }
              const maxVal = Math.max(
                1,
                ...trend.map((pt) =>
                  trendMetric === 'duration_ms' ? pt.duration_ms : pt.tokens
                )
              )
              return (
                <div className='flex h-full flex-col justify-between gap-2 pt-2'>
                  <div className='flex items-center justify-between text-[10px] text-muted-foreground'>
                    <span>
                      峰值：
                      {trendMetric === 'duration_ms'
                        ? fmtDuration(maxVal)
                        : fmtTokens(maxVal)}
                    </span>
                    <span>共 {trend.length} 次</span>
                  </div>
                  <div className='flex flex-1 items-end gap-1 border-b pb-1'>
                    {trend.map((pt) => {
                      const val =
                        trendMetric === 'duration_ms'
                          ? pt.duration_ms
                          : pt.tokens
                      const pct = Math.max(4, Math.round((val / maxVal) * 100))
                      const color = STATUS_COLORS[pt.status] ?? '#64748b'
                      return (
                        <div
                          key={pt.id}
                          title={`${pt.title || pt.id} | ${STATUS_ZH[pt.status] ?? pt.status} | 耗时 ${fmtDuration(pt.duration_ms)} | Token ${fmtTokens(pt.tokens)}`}
                          className='group relative flex h-full flex-1 flex-col items-center justify-end'
                        >
                          <div
                            className='w-full max-w-[22px] rounded-t-sm transition-opacity group-hover:opacity-80'
                            style={{ height: `${pct}%`, backgroundColor: color }}
                          />
                        </div>
                      )
                    })}
                  </div>
                  <div className='flex justify-between text-[10px] text-muted-foreground'>
                    <span>{trend[0]?.label ?? ''}</span>
                    <span>{trend[trend.length - 1]?.label ?? ''}</span>
                  </div>
                </div>
              )
            })()}
          </CardContent>
        </Card>

        <Card>
          <CardHeader className='pb-2'>
            <CardTitle className='text-sm'>运行结果分布</CardTitle>
          </CardHeader>
          <CardContent className='flex h-64 flex-col items-center justify-center gap-4'>
            {(() => {
              const totalCount = pieData.reduce((s, d) => s + d.count, 0)
              if (totalCount === 0) {
                return (
                  <p className='text-xs text-muted-foreground'>暂无状态分布</p>
                )
              }
              const r = 48
              const circ = 2 * Math.PI * r
              const segments = pieData.reduce<
                Array<{
                  status: string
                  label: string
                  count: number
                  dash: number
                  offset: number
                }>
              >((acc, entry) => {
                const prevLen =
                  acc.length > 0
                    ? acc[acc.length - 1].offset + acc[acc.length - 1].dash
                    : 0
                const dash = (entry.count / totalCount) * circ
                acc.push({
                  status: entry.status,
                  label: entry.label,
                  count: entry.count,
                  dash,
                  offset: prevLen,
                })
                return acc
              }, [])
              return (
                <>
                  <svg viewBox='0 0 140 140' className='size-36 -rotate-90'>
                    {segments.map((seg) => (
                      <circle
                        key={seg.status}
                        cx='70'
                        cy='70'
                        r={r}
                        fill='transparent'
                        stroke={STATUS_COLORS[seg.status] ?? '#64748b'}
                        strokeWidth='20'
                        strokeDasharray={`${seg.dash} ${circ - seg.dash}`}
                        strokeDashoffset={-seg.offset}
                      >
                        <title>{`${seg.label}: ${seg.count}`}</title>
                      </circle>
                    ))}
                  </svg>
                  <div className='flex flex-wrap justify-center gap-3 text-[11px]'>
                    {pieData.map((entry) => (
                      <span
                        key={entry.status}
                        className='flex items-center gap-1.5'
                      >
                        <span
                          className='inline-block size-2.5 rounded-full'
                          style={{
                            backgroundColor:
                              STATUS_COLORS[entry.status] ?? '#64748b',
                          }}
                        />
                        <span>
                          {entry.label} ({entry.count})
                        </span>
                      </span>
                    ))}
                  </div>
                </>
              )
            })()}
          </CardContent>
        </Card>
      </div>

      {/* ==================== 第三层：中文失败归因 + 过滤列表 ==================== */}
      <Card>
        <CardHeader className='space-y-3 pb-3'>
          {act?.failure_groups && act.failure_groups.length > 0 && (
            <div className='flex flex-wrap items-center gap-2 rounded-md border border-red-200 bg-red-50/60 px-3 py-2 text-xs dark:border-red-900/40 dark:bg-red-950/20'>
              <AlertTriangle className='size-3.5 text-red-600' />
              <span className='font-medium text-red-700 dark:text-red-400'>
                失败归因分布：
              </span>
              {act.failure_groups.map((grp) => (
                <Badge key={grp.key} variant='destructive' className='text-[11px]'>
                  {grp.label}: {grp.count}
                </Badge>
              ))}
            </div>
          )}

          <div className='flex flex-wrap items-center gap-2'>
            <div className='relative min-w-56 flex-1'>
              <Search className='absolute top-2.5 left-2.5 size-4 text-muted-foreground' />
              <Input
                className='pl-8'
                placeholder='搜索 ID、任务目标、工具或失败原因...'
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
                <SelectItem value='job'>多轮任务</SelectItem>
                <SelectItem value='run'>单次对话</SelectItem>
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
                <SelectItem value='completed'>已完成</SelectItem>
                <SelectItem value='failed'>失败</SelectItem>
                <SelectItem value='blocked'>受阻</SelectItem>
                <SelectItem value='waiting_human'>待人工确认</SelectItem>
                <SelectItem value='cancelled'>已取消</SelectItem>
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
                <TableHead>状态</TableHead>
                <TableHead>类型 / 时间</TableHead>
                <TableHead>任务目标</TableHead>
                <TableHead>耗时 / Token</TableHead>
                <TableHead>输出或失败摘要</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {(act?.items ?? []).map((row) => (
                <TableRow
                  key={`${row.kind}-${row.id}`}
                  className='cursor-pointer hover:bg-muted/50'
                  onClick={() => setSelectedRow(row)}
                >
                  <TableCell>
                    <StatusBadge status={row.status} />
                  </TableCell>
                  <TableCell>
                    <Badge variant='outline' className='text-[11px]'>
                      {row.kind === 'job'
                        ? `多轮 ${row.epochs_used}/${row.max_epochs}`
                        : '单次对话'}
                    </Badge>
                    <div className='mt-0.5 text-[11px] text-muted-foreground'>
                      {devMode ? (
                        <span className='font-mono'>{row.id}</span>
                      ) : (
                        row.created_at.replace('T', ' ').replace('Z', '') || '-'
                      )}
                    </div>
                  </TableCell>
                  <TableCell className='max-w-sm truncate text-xs font-medium'>
                    {row.title}
                  </TableCell>
                  <TableCell className='text-xs'>
                    <div>{fmtDuration(row.duration_ms)}</div>
                    <div className='text-[11px] text-muted-foreground'>
                      {fmtTokens(row.tokens_in + row.tokens_out)}
                      {row.replans > 0 ? ` · 重规划 ${row.replans}` : ''}
                    </div>
                  </TableCell>
                  <TableCell className='max-w-xs truncate text-xs text-muted-foreground'>
                    {typeof row.failure_reason === 'string' && row.failure_reason
                      ? row.failure_reason
                      : typeof row.summary_text === 'string' && row.summary_text
                        ? row.summary_text
                        : '-'}
                  </TableCell>
                </TableRow>
              ))}
              {act && act.items.length === 0 && (
                <TableRow>
                  <TableCell
                    colSpan={5}
                    className='py-8 text-center text-xs text-muted-foreground'
                  >
                    暂无匹配的运行记录
                  </TableCell>
                </TableRow>
              )}
            </TableBody>
          </Table>

          <div className='flex items-center justify-between pt-3 text-xs text-muted-foreground'>
            <span>
              第 {act?.page ?? 1} / {act?.total_pages ?? 1} 页 · 共{' '}
              {act?.total ?? 0} 条（点击任意行查看现场或转入评测集）
            </span>
            <div className='flex items-center gap-2'>
              <Button
                variant='outline'
                size='sm'
                disabled={(act?.page ?? 1) <= 1}
                onClick={() => setActPage(Math.max(1, actPage - 1))}
              >
                <ChevronLeft className='size-3.5' />
                上一页
              </Button>
              <Button
                variant='outline'
                size='sm'
                disabled={(act?.page ?? 1) >= (act?.total_pages ?? 1)}
                onClick={() => setActPage(actPage + 1)}
              >
                下一页
                <ChevronRight className='size-3.5' />
              </Button>
            </div>
          </div>
        </CardContent>
      </Card>

      {/* ==================== 第四层：现场详情抽屉 + 一键转 Eval ==================== */}
      <Sheet
        open={Boolean(selectedRow)}
        onOpenChange={(open) => {
          if (!open) setSelectedRow(null)
        }}
      >
        <SheetContent className='w-full overflow-y-auto sm:max-w-xl'>
          {selectedRow && (
            <>
              <SheetHeader>
                <SheetTitle className='flex items-center gap-2 text-sm'>
                  <span className='line-clamp-2'>
                    {devMode ? selectedRow.id : selectedRow.title}
                  </span>
                  <StatusBadge status={selectedRow.status} />
                </SheetTitle>
                <SheetDescription className='text-xs'>
                  {selectedRow.kind === 'job' ? '多轮任务' : '单次对话'} · 耗时{' '}
                  {fmtDuration(selectedRow.duration_ms)} · Token{' '}
                  {fmtTokens(selectedRow.tokens_in + selectedRow.tokens_out)}
                  {selectedRow.tokens_cached
                    ? `（缓存命中 ${fmtTokens(selectedRow.tokens_cached)}）`
                    : ''}
                </SheetDescription>
              </SheetHeader>

              <div className='mt-4 space-y-4 text-xs'>
                <div className='space-y-1'>
                  <div className='font-semibold text-muted-foreground'>
                    1. 用户原始目标
                  </div>
                  <div className='rounded-md border bg-muted/40 p-3 whitespace-pre-wrap'>
                    {selectedRow.title}
                  </div>
                </div>

                <div className='space-y-1'>
                  <div className='font-semibold text-muted-foreground'>
                    2. 实际输出或失败原因
                  </div>
                  <div className='rounded-md border bg-muted/30 p-3 whitespace-pre-wrap'>
                    {selectedRow.failure_reason ||
                      selectedRow.summary_text ||
                      '（无结论文本）'}
                  </div>
                </div>

                <div className='space-y-1.5'>
                  <div className='font-semibold text-muted-foreground'>
                    3. 执行步骤轨迹
                  </div>
                  {selectedRow.steps && selectedRow.steps.length > 0 ? (
                    <div className='space-y-1'>
                      {selectedRow.steps.map((st, idx) => (
                        <div
                          key={`${st.step_id}-${idx}`}
                          className='flex items-center justify-between rounded border px-2.5 py-1.5 font-mono text-[11px]'
                        >
                          <span>
                            {devMode ? st.step_id : `第 ${idx + 1} 步`} ·{' '}
                            <strong>{st.tool}</strong>
                          </span>
                          <span className='flex items-center gap-2'>
                            <Badge
                              variant={
                                st.status === 'passed'
                                  ? 'outline'
                                  : 'destructive'
                              }
                              className='text-[10px]'
                            >
                              {st.status}
                            </Badge>
                            {st.error_code ? (
                              <span className='text-red-500'>
                                {st.error_code}
                              </span>
                            ) : null}
                            <span className='text-muted-foreground'>
                              {fmtDuration(st.duration_ms)}
                            </span>
                          </span>
                        </div>
                      ))}
                    </div>
                  ) : (
                    <p className='text-muted-foreground'>
                      {selectedRow.tools.length > 0
                        ? `使用工具：${selectedRow.tools.join(', ')}`
                        : '暂无工具步骤（可能在规划/反问阶段结束）。'}
                    </p>
                  )}
                </div>

                <div className='space-y-2 rounded-md border bg-muted/20 p-3'>
                  <div className='font-semibold'>
                    沉淀为回归评测用例（方案 C 闭环）
                  </div>
                  <p className='text-[11px] text-muted-foreground'>
                    将本次真实任务的输入与期望工具保存为固定回归考题，后续可在「评测体系」页签中反复验证是否修复。
                  </p>
                  <div className='flex flex-wrap items-center gap-2 pt-1'>
                    <Select
                      value={promoteCategory}
                      onValueChange={setPromoteCategory}
                    >
                      <SelectTrigger className='h-8 w-36 text-xs'>
                        <SelectValue />
                      </SelectTrigger>
                      <SelectContent>
                        <SelectItem value='flow'>flow (流程)</SelectItem>
                        <SelectItem value='explore'>explore (探索)</SelectItem>
                        <SelectItem value='code_runner'>
                          code_runner (代码)
                        </SelectItem>
                        <SelectItem value='hybrid'>hybrid (混合)</SelectItem>
                        <SelectItem value='safety'>safety (安全)</SelectItem>
                      </SelectContent>
                    </Select>
                    <Button
                      size='sm'
                      disabled={promoteMutation.isPending}
                      onClick={() => promoteMutation.mutate(selectedRow)}
                    >
                      <PlusCircle className='size-3.5' />
                      一键加入评测集
                    </Button>
                    <Button
                      size='sm'
                      variant='outline'
                      onClick={() => onNavigateDetail(selectedRow.detail_path)}
                    >
                      <ExternalLink className='size-3.5' />
                      完整追踪页
                    </Button>
                  </div>
                </div>

                <DebugInfoBox
                  items={[
                    { label: '记录类型', value: selectedRow.kind },
                    { label: '追踪 ID', value: selectedRow.id },
                  ]}
                />
              </div>
            </>
          )}
        </SheetContent>
      </Sheet>
    </div>
  )
}
