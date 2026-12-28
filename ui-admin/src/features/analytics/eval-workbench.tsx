import { useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import {
  AlertTriangle,
  ArrowRight,
  CheckCircle2,
  ChevronLeft,
  ChevronRight,
  GitCompare,
  Play,
  Search,
  XCircle,
} from 'lucide-react'
import {
  api,
  type AnalyticsEvalsResponse,
  type EvalCaseRow,
  type EvalRunHistoryItem,
} from '@/lib/jagent'
import { useDeveloperMode } from '@/context/developer-mode-context'
import { DebugInfoBox } from '@/components/debug-info-box'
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

function fmtDuration(ms: number): string {
  if (!ms) return '-'
  if (ms < 1000) return `${ms}ms`
  return `${(ms / 1000).toFixed(1)}s`
}

function fmtTokens(n: number): string {
  if (!n) return '-'
  if (n >= 1000) return `${(n / 1000).toFixed(1)}k`
  return String(n)
}

function fmtPct(v: number | undefined): string {
  if (v === undefined || Number.isNaN(v)) return '0.0%'
  return `${(v * 100).toFixed(1)}%`
}

function statusLabel(status: EvalCaseRow['baseline_status']): string {
  if (status === 'passed') return '通过'
  if (status === 'failed') return '失败'
  return '未运行'
}

function formatRunLabel(h: EvalRunHistoryItem, devMode: boolean): string {
  const modeZh = h.mode === 'online' ? '在线评测' : '离线评测'
  const ts = h.timestamp
    ? h.timestamp.slice(5, 16).replace('T', ' ')
    : '历史快照'
  const base = `${ts} · ${modeZh} · ${(h.pass_rate * 100).toFixed(1)}%`
  return devMode ? `${base} (${h.run_id})` : base
}

interface EvalWorkbenchProps {
  ev: AnalyticsEvalsResponse | undefined
  evalQ: string
  setEvalQ: (v: string) => void
  evalCategory: string
  setEvalCategory: (v: string) => void
  evalMode: string
  setEvalMode: (v: string) => void
  evalStatus: string
  setEvalStatus: (v: string) => void
  evalRunId: string
  setEvalRunId: (v: string) => void
  evalPage: number
  setEvalPage: (v: number) => void
  evalSize: number
  setEvalSize: (v: number) => void
  hideUnrun: boolean
  setHideUnrun: (v: boolean) => void
  isRunningMutation: boolean
  onRunEval: (mode: 'offline' | 'online') => void
}

export function EvalWorkbench({
  ev,
  evalQ,
  setEvalQ,
  evalCategory,
  setEvalCategory,
  evalMode,
  setEvalMode,
  evalStatus,
  setEvalStatus,
  evalRunId,
  setEvalRunId,
  evalPage,
  setEvalPage,
  evalSize,
  setEvalSize,
  hideUnrun,
  setHideUnrun,
  isRunningMutation,
  onRunEval,
}: EvalWorkbenchProps) {
  const { devMode } = useDeveloperMode()
  const [selectedCase, setSelectedCase] = useState<EvalCaseRow | null>(null)
  const history = ev?.history ?? []
  const [diffBaseSel, setDiffBaseSel] = useState<string>('')
  const [diffTargetSel, setDiffTargetSel] = useState<string>('')
  const diffTarget = diffTargetSel || (history[0]?.run_id ?? '')
  const diffBase =
    diffBaseSel || (history.length >= 2 ? history[1].run_id : 'baseline')

  const diffQuery = useQuery({
    queryKey: ['analytics-evals-diff', diffBase, diffTarget],
    queryFn: () => api.analyticsEvalsDiff(diffBase, diffTarget),
    enabled: Boolean(diffBase && diffTarget && diffBase !== diffTarget),
  })

  const meta = ev?.baseline_meta
  const evaluated =
    (ev?.summary.baseline_passed ?? 0) + (ev?.summary.baseline_failed ?? 0)
  const visibleItems = ev?.items ?? []

  const openCaseById = (caseId: string) => {
    const found = (ev?.items ?? []).find((item) => item.id === caseId)
    if (found) setSelectedCase(found)
  }

  return (
    <div className='space-y-4 pt-2'>
      {/* ==================== 第一层：操作栏 + 健康度总览 ==================== */}
      <div className='flex flex-wrap items-center justify-between gap-2 rounded-lg border bg-card px-4 py-2.5'>
        <div className='flex flex-wrap items-center gap-2 text-xs text-muted-foreground'>
          {ev?.active_run ? (
            <Badge variant='secondary' className='animate-pulse'>
              正在后台运行{ev.active_run.mode === 'online' ? '在线' : '离线'}
              评测…
              {devMode ? ` (${ev.active_run.run_id})` : ''}
            </Badge>
          ) : (
            <span>查看快照：</span>
          )}
          <Select
            value={evalRunId || 'baseline'}
            onValueChange={(v) => {
              setEvalRunId(v === 'baseline' ? '' : v)
              setEvalPage(1)
            }}
          >
            <SelectTrigger className='h-8 w-64 text-xs'>
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              <SelectItem value='baseline'>当前基线（最新结果）</SelectItem>
              {history.map((h) => (
                <SelectItem key={h.run_id} value={h.run_id}>
                  {formatRunLabel(h, devMode)}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
        </div>
        <div className='flex items-center gap-2'>
          <Button
            size='sm'
            variant='outline'
            disabled={Boolean(ev?.active_run) || isRunningMutation}
            onClick={() => onRunEval('offline')}
          >
            <Play className='size-3.5' />
            运行离线评测
          </Button>
          <Button
            size='sm'
            disabled={Boolean(ev?.active_run) || isRunningMutation}
            onClick={() => onRunEval('online')}
          >
            <Play className='size-3.5' />
            运行在线评测
          </Button>
        </div>
      </div>

      <div className='grid gap-3 sm:grid-cols-2 lg:grid-cols-5'>
        <Card>
          <CardHeader className='pb-1'>
            <CardTitle className='text-xs text-muted-foreground'>
              任务通过率（已跑）
            </CardTitle>
          </CardHeader>
          <CardContent>
            <div className='text-2xl font-bold'>
              {fmtPct(ev?.summary.baseline_pass_rate)}
            </div>
            <p className='text-xs text-muted-foreground'>
              {ev?.summary.baseline_passed ?? 0} / {evaluated} 通过（共{' '}
              {ev?.summary.total_cases ?? 0} 条）
            </p>
          </CardContent>
        </Card>
        <Card>
          <CardHeader className='pb-1'>
            <CardTitle className='text-xs text-muted-foreground'>
              首轮规划成功率
            </CardTitle>
          </CardHeader>
          <CardContent>
            <div className='text-2xl font-bold'>
              {meta ? fmtPct(meta.first_try_plan_rate) : '-'}
            </div>
            <p className='text-xs text-muted-foreground'>
              模型：{meta?.model || '-'}
            </p>
          </CardContent>
        </Card>
        <Card>
          <CardHeader className='pb-1'>
            <CardTitle className='text-xs text-muted-foreground'>
              KV 缓存命中率
            </CardTitle>
          </CardHeader>
          <CardContent>
            <div className='text-2xl font-bold text-emerald-600'>
              {meta ? fmtPct(meta.cache_hit_rate) : '-'}
            </div>
            <p className='text-xs text-muted-foreground'>
              命中 {fmtTokens(meta?.total_tokens_cached ?? 0)} / 输入{' '}
              {fmtTokens(meta?.total_tokens_in ?? 0)}
            </p>
          </CardContent>
        </Card>
        <Card>
          <CardHeader className='pb-1'>
            <CardTitle className='text-xs text-muted-foreground'>
              P50 / P95 耗时
            </CardTitle>
          </CardHeader>
          <CardContent>
            <div className='text-2xl font-bold'>
              {meta ? `${fmtDuration(meta.p50_ms)} / ${fmtDuration(meta.p95_ms)}` : '-'}
            </div>
            <p className='text-xs text-muted-foreground'>
              时间：{meta?.timestamp || '-'}
            </p>
          </CardContent>
        </Card>
        <Card>
          <CardHeader className='pb-1'>
            <CardTitle className='text-xs text-muted-foreground'>
              分类通过概览
            </CardTitle>
          </CardHeader>
          <CardContent className='space-y-1.5'>
            {(ev?.by_category ?? [])
              .filter((c) => c.passed + c.failed > 0)
              .map((c) => (
                <div key={c.category} className='flex items-center gap-2 text-xs'>
                  <span className='w-20 truncate font-mono text-muted-foreground'>
                    {c.category}
                  </span>
                  <div className='h-2 flex-1 overflow-hidden rounded-full bg-muted'>
                    <div
                      className='h-full bg-emerald-500'
                      style={{ width: `${Math.round(c.pass_rate * 100)}%` }}
                    />
                  </div>
                  <span className='w-10 text-right font-medium'>
                    {c.passed}/{c.passed + c.failed}
                  </span>
                </div>
              ))}
          </CardContent>
        </Card>
      </div>

      {/* ==================== 第二层：A/B 对比（Braintrust 风格） ==================== */}
      {history.length >= 1 && (
        <Card>
          <CardHeader className='pb-2'>
            <div className='flex flex-wrap items-center justify-between gap-2'>
              <CardTitle className='flex items-center gap-2 text-sm'>
                <GitCompare className='size-4 text-primary' />
                版本对比 (A vs B Diff)
              </CardTitle>
              <div className='flex flex-wrap items-center gap-2 text-xs'>
                <span className='text-muted-foreground'>基准 A：</span>
                <Select value={diffBase} onValueChange={setDiffBaseSel}>
                  <SelectTrigger className='h-7 w-48 text-xs'>
                    <SelectValue placeholder='选择基准运行' />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value='baseline'>当前基线</SelectItem>
                    {history.map((h) => (
                      <SelectItem key={h.run_id} value={h.run_id}>
                        {formatRunLabel(h, devMode)}
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
                <ArrowRight className='size-3.5 text-muted-foreground' />
                <span className='text-muted-foreground'>目标 B：</span>
                <Select value={diffTarget} onValueChange={setDiffTargetSel}>
                  <SelectTrigger className='h-7 w-48 text-xs'>
                    <SelectValue placeholder='选择目标运行' />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value='baseline'>当前基线</SelectItem>
                    {history.map((h) => (
                      <SelectItem key={h.run_id} value={h.run_id}>
                        {formatRunLabel(h, devMode)}
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
              </div>
            </div>
          </CardHeader>
          <CardContent>
            {diffBase === diffTarget ? (
              <p className='text-xs text-muted-foreground'>
                请选择不同的基准 A 与目标 B 进行对比。
              </p>
            ) : diffQuery.data ? (
              <div className='space-y-3'>
                <div className='grid gap-2 sm:grid-cols-4'>
                  <div className='rounded-md border p-2.5 text-xs'>
                    <div className='text-muted-foreground'>通过率变化</div>
                    <div
                      className={`mt-1 text-base font-bold ${
                        diffQuery.data.diff.pass_rate_delta >= 0
                          ? 'text-emerald-600'
                          : 'text-red-600'
                      }`}
                    >
                      {diffQuery.data.diff.pass_rate_delta >= 0 ? '+' : ''}
                      {(diffQuery.data.diff.pass_rate_delta * 100).toFixed(1)}%
                    </div>
                  </div>
                  <div className='rounded-md border p-2.5 text-xs'>
                    <div className='text-muted-foreground'>P50 耗时变化</div>
                    <div className='mt-1 text-base font-bold'>
                      {diffQuery.data.diff.p50_ms_delta >= 0 ? '+' : ''}
                      {diffQuery.data.diff.p50_ms_delta}ms
                    </div>
                  </div>
                  <div className='rounded-md border p-2.5 text-xs'>
                    <div className='text-muted-foreground'>新增通过</div>
                    <div className='mt-1 text-base font-bold text-emerald-600'>
                      {diffQuery.data.diff.improvements.length} 条
                    </div>
                  </div>
                  <div className='rounded-md border p-2.5 text-xs'>
                    <div className='text-muted-foreground'>退化失败</div>
                    <div
                      className={`mt-1 text-base font-bold ${
                        diffQuery.data.diff.regressions.length > 0
                          ? 'text-red-600'
                          : 'text-muted-foreground'
                      }`}
                    >
                      {diffQuery.data.diff.regressions.length} 条
                    </div>
                  </div>
                </div>
                {(diffQuery.data.diff.regressions.length > 0 ||
                  diffQuery.data.diff.improvements.length > 0) && (
                  <div className='flex flex-wrap gap-2 text-xs'>
                    {diffQuery.data.diff.regressions.map((cid) => (
                      <Badge
                        key={`reg-${cid}`}
                        variant='destructive'
                        className='cursor-pointer font-mono text-[11px]'
                        onClick={() => openCaseById(cid)}
                      >
                        退化: {cid}
                      </Badge>
                    ))}
                    {diffQuery.data.diff.improvements.map((cid) => (
                      <Badge
                        key={`imp-${cid}`}
                        className='cursor-pointer bg-emerald-600 font-mono text-[11px] hover:bg-emerald-700'
                        onClick={() => openCaseById(cid)}
                      >
                        修复: {cid}
                      </Badge>
                    ))}
                  </div>
                )}
              </div>
            ) : diffQuery.isError ? (
              <p className='text-xs text-destructive'>
                计算对比失败：
                {diffQuery.error instanceof Error
                  ? diffQuery.error.message
                  : '请求失败'}
              </p>
            ) : (
              <p className='text-xs text-muted-foreground'>正在计算对比结果…</p>
            )}
          </CardContent>
        </Card>
      )}

      {/* ==================== 第三层：失败优先分组 + 用例列表 ==================== */}
      <Card>
        <CardHeader className='space-y-3 pb-3'>
          {ev?.failure_groups && ev.failure_groups.length > 0 && (
            <div className='flex flex-wrap items-center gap-2 rounded-md border border-red-200 bg-red-50/60 px-3 py-2 text-xs dark:border-red-900/40 dark:bg-red-950/20'>
              <AlertTriangle className='size-3.5 text-red-600' />
              <span className='font-medium text-red-700 dark:text-red-400'>
                失败归因分布：
              </span>
              {ev.failure_groups.map((grp) => (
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
              <SelectTrigger className='w-32'>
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
              <SelectTrigger className='w-28'>
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                <SelectItem value='all'>全部状态</SelectItem>
                <SelectItem value='failed'>仅失败</SelectItem>
                <SelectItem value='passed'>仅通过</SelectItem>
                <SelectItem value='unrun'>未运行</SelectItem>
              </SelectContent>
            </Select>
            <Button
              size='sm'
              variant={hideUnrun ? 'secondary' : 'outline'}
              onClick={() => setHideUnrun(!hideUnrun)}
            >
              {hideUnrun ? '已隐藏未跑用例' : '显示未跑用例'}
            </Button>
          </div>
        </CardHeader>

        <CardContent>
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>结果</TableHead>
                <TableHead>测试内容 (Prompt)</TableHead>
                <TableHead>分类 / 模式</TableHead>
                <TableHead>分项断言</TableHead>
                <TableHead>状态 (实际 / 期望)</TableHead>
                <TableHead>耗时 / Token</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {visibleItems.map((item) => {
                const checks = item.checks ?? []
                const passedChecks = checks.filter((c) => c.passed).length
                const failedCheck = checks.find((c) => !c.passed)
                return (
                  <TableRow
                    key={`${item.suite}-${item.id}`}
                    className='cursor-pointer hover:bg-muted/50'
                    onClick={() => setSelectedCase(item)}
                  >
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
                        {statusLabel(item.baseline_status)}
                      </Badge>
                    </TableCell>
                    <TableCell className='max-w-sm text-xs'>
                      <div className='line-clamp-2 font-medium'>
                        {item.prompt}
                      </div>
                      {devMode ? (
                        <div className='mt-0.5 font-mono text-[10px] text-muted-foreground'>
                          {item.id}
                        </div>
                      ) : null}
                    </TableCell>
                    <TableCell>
                      <Badge variant='outline' className='text-[11px]'>
                        {item.category}
                      </Badge>
                      <div className='mt-0.5 text-[11px] text-muted-foreground'>
                        {item.mode === 'online' ? '在线' : '离线'}
                      </div>
                    </TableCell>
                    <TableCell className='text-xs'>
                      {checks.length > 0 ? (
                        <div>
                          <span
                            className={
                              passedChecks === checks.length
                                ? 'text-emerald-600'
                                : 'font-medium text-red-600'
                            }
                          >
                            {passedChecks}/{checks.length} 项通过
                          </span>
                          {failedCheck && (
                            <div className='max-w-48 truncate text-[11px] text-red-500'>
                              {failedCheck.label}: {failedCheck.reason}
                            </div>
                          )}
                        </div>
                      ) : item.reasons.length > 0 ? (
                        <span className='max-w-48 truncate text-[11px] text-red-500'>
                          {item.reasons[0]}
                        </span>
                      ) : (
                        <span className='text-muted-foreground'>-</span>
                      )}
                    </TableCell>
                    <TableCell className='font-mono text-xs'>
                      {item.actual_status ? (
                        <span>
                          <span
                            className={
                              item.baseline_status === 'failed'
                                ? 'font-semibold text-red-600'
                                : ''
                            }
                          >
                            {item.actual_status}
                          </span>
                          <span className='text-muted-foreground'>
                            {' '}
                            / {item.expected_status}
                          </span>
                        </span>
                      ) : (
                        <span className='text-muted-foreground'>
                          - / {item.expected_status}
                        </span>
                      )}
                    </TableCell>
                    <TableCell className='text-xs'>
                      <div>{fmtDuration(item.duration_ms)}</div>
                      <div className='text-[11px] text-muted-foreground'>
                        {fmtTokens(item.tokens_in + item.tokens_out)}
                        {item.tokens_cached && item.tokens_in
                          ? ` · 缓存 ${Math.round((item.tokens_cached / item.tokens_in) * 100)}%`
                          : ''}
                      </div>
                    </TableCell>
                  </TableRow>
                )
              })}
              {visibleItems.length === 0 && (
                <TableRow>
                  <TableCell
                    colSpan={6}
                    className='py-8 text-center text-xs text-muted-foreground'
                  >
                    当前筛选条件下暂无用例
                  </TableCell>
                </TableRow>
              )}
            </TableBody>
          </Table>

          <div className='flex items-center justify-between pt-3 text-xs text-muted-foreground'>
            <span>
              共 {ev?.total ?? 0} 条，第 {ev?.page ?? 1} /{' '}
              {ev?.total_pages ?? 1} 页（失败用例已置顶）
            </span>
            <div className='flex items-center gap-2'>
              <Select
                value={String(evalSize)}
                onValueChange={(v) => {
                  setEvalSize(Number(v))
                  setEvalPage(1)
                }}
              >
                <SelectTrigger className='h-8 w-24 text-xs'>
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  <SelectItem value='20'>20 条/页</SelectItem>
                  <SelectItem value='50'>50 条/页</SelectItem>
                  <SelectItem value='100'>100 条/页</SelectItem>
                </SelectContent>
              </Select>
              <Button
                variant='outline'
                size='sm'
                disabled={(ev?.page ?? 1) <= 1}
                onClick={() => setEvalPage(Math.max(1, evalPage - 1))}
              >
                <ChevronLeft className='size-3.5' />
                上一页
              </Button>
              <Button
                variant='outline'
                size='sm'
                disabled={(ev?.page ?? 1) >= (ev?.total_pages ?? 1)}
                onClick={() => setEvalPage(evalPage + 1)}
              >
                下一页
                <ChevronRight className='size-3.5' />
              </Button>
            </div>
          </div>
        </CardContent>
      </Card>

      {/* ==================== 第四层：用例详情抽屉（LangSmith + Promptfoo） ==================== */}
      <Sheet
        open={Boolean(selectedCase)}
        onOpenChange={(open) => {
          if (!open) setSelectedCase(null)
        }}
      >
        <SheetContent className='w-full overflow-y-auto sm:max-w-xl'>
          {selectedCase && (
            <>
              <SheetHeader>
                <SheetTitle className='flex items-center gap-2 text-sm'>
                  <span className='line-clamp-2'>
                    {devMode ? selectedCase.id : selectedCase.prompt}
                  </span>
                  <Badge
                    variant={
                      selectedCase.baseline_status === 'passed'
                        ? 'default'
                        : selectedCase.baseline_status === 'failed'
                          ? 'destructive'
                          : 'secondary'
                    }
                  >
                    {statusLabel(selectedCase.baseline_status)}
                  </Badge>
                </SheetTitle>
                <SheetDescription className='text-xs'>
                  分类：{selectedCase.category} · 耗时：
                  {fmtDuration(selectedCase.duration_ms)} · Token：
                  {fmtTokens(selectedCase.tokens_in + selectedCase.tokens_out)}
                </SheetDescription>
              </SheetHeader>

              <div className='mt-4 space-y-4 text-xs'>
                <div className='space-y-1'>
                  <div className='font-semibold text-muted-foreground'>
                    1. 测试 Prompt
                  </div>
                  <div className='rounded-md border bg-muted/40 p-3 whitespace-pre-wrap'>
                    {selectedCase.prompt}
                  </div>
                </div>

                <div className='space-y-1.5'>
                  <div className='font-semibold text-muted-foreground'>
                    2. 分项打分器 (Graders)
                  </div>
                  {selectedCase.checks && selectedCase.checks.length > 0 ? (
                    <div className='space-y-1.5'>
                      {selectedCase.checks.map((chk, idx) => (
                        <div
                          key={`${chk.name}-${idx}`}
                          className={`rounded-md border p-2.5 ${
                            chk.passed
                              ? 'border-emerald-200 bg-emerald-50/40 dark:border-emerald-900/40 dark:bg-emerald-950/20'
                              : 'border-red-200 bg-red-50/50 dark:border-red-900/40 dark:bg-red-950/20'
                          }`}
                        >
                          <div className='flex items-center justify-between gap-2'>
                            <span className='flex items-center gap-1.5 font-medium'>
                              {chk.passed ? (
                                <CheckCircle2 className='size-3.5 text-emerald-600' />
                              ) : (
                                <XCircle className='size-3.5 text-red-600' />
                              )}
                              {chk.label}
                            </span>
                            <Badge variant='outline' className='text-[10px]'>
                              {chk.grader_type || 'code'}
                            </Badge>
                          </div>
                          <div className='mt-1 grid grid-cols-2 gap-2 text-[11px] text-muted-foreground'>
                            <div>期望：{chk.expected || '-'}</div>
                            <div>实际：{chk.actual || '-'}</div>
                          </div>
                          {!chk.passed && chk.reason && (
                            <div className='mt-1 text-[11px] text-red-600'>
                              原因：{chk.reason}
                            </div>
                          )}
                        </div>
                      ))}
                    </div>
                  ) : selectedCase.reasons.length > 0 ? (
                    <ul className='list-disc space-y-1 pl-4 text-red-600'>
                      {selectedCase.reasons.map((r, i) => (
                        <li key={i}>{r}</li>
                      ))}
                    </ul>
                  ) : (
                    <p className='text-muted-foreground'>
                      旧版基线快照无分项明细，重跑一次评测即可采集完整证据。
                    </p>
                  )}
                </div>

                <div className='space-y-1'>
                  <div className='font-semibold text-muted-foreground'>
                    3. 模型实际输出原文
                  </div>
                  <div className='rounded-md border bg-muted/30 p-3 whitespace-pre-wrap'>
                    {selectedCase.actual_output ||
                      '（无输出文本，请重跑新版评测以采集）'}
                  </div>
                </div>

                <div className='space-y-1.5'>
                  <div className='font-semibold text-muted-foreground'>
                    4. 执行步骤轨迹 (Trace Steps)
                  </div>
                  {selectedCase.trace_steps &&
                  selectedCase.trace_steps.length > 0 ? (
                    <div className='space-y-1'>
                      {selectedCase.trace_steps.map((st, idx) => (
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
                      {selectedCase.tools_used &&
                      selectedCase.tools_used.length > 0
                        ? `已调用工具：${selectedCase.tools_used.join(', ')}`
                        : '暂无步骤轨迹（可能是 Planner 直接反问或未产生工具步骤）。'}
                    </p>
                  )}
                </div>

                <DebugInfoBox
                  items={[
                    { label: '用例 ID', value: selectedCase.id },
                    { label: '所属套件', value: selectedCase.suite },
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
