import { useState } from 'react'
import { useNavigate } from '@tanstack/react-router'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { toast } from 'sonner'
import { BarChart3, RefreshCw } from 'lucide-react'
import { api, friendlyErrorMessage } from '@/lib/jagent'
import { AppHeader } from '@/components/layout/app-header'
import { Main } from '@/components/layout/main'
import { Button } from '@/components/ui/button'
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs'
import { ActivityWorkbench } from './activity-workbench'
import { ContextWorkbench } from './context-workbench'
import { EvalWorkbench } from './eval-workbench'

export function AnalyticsPage() {
  const navigate = useNavigate()
  const [tab, setTab] = useState<'activity' | 'evals' | 'context'>('activity')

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
  const [evalRunId, setEvalRunId] = useState('')
  const [evalPage, setEvalPage] = useState(1)
  const [evalSize, setEvalSize] = useState(50)
  const [hideUnrun, setHideUnrun] = useState(true)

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
      evalRunId,
      hideUnrun,
      evalPage,
      evalSize,
    ],
    queryFn: () =>
      api.analyticsEvals({
        q: evalQ.trim(),
        category: evalCategory === 'all' ? '' : evalCategory,
        mode: evalMode,
        status: evalStatus,
        run_id: evalRunId,
        hide_unrun: hideUnrun && evalStatus === 'all',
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
      toast.error(friendlyErrorMessage(err))
    },
  })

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
              真实运行复盘（Jobs / Runs）与标准评测体系（Eval），支持从线上问题一键沉淀回归用例
            </p>
          </div>
          <Button
            variant='outline'
            size='sm'
            onClick={() => {
              if (tab === 'activity') activityQuery.refetch()
              else if (tab === 'evals') evalsQuery.refetch()
              else void queryClient.invalidateQueries({ queryKey: ['context-sessions'] })
            }}
          >
            <RefreshCw className='size-3.5' />
            刷新
          </Button>
        </div>

        <Tabs
          value={tab}
          onValueChange={(v) => setTab(v as 'activity' | 'evals' | 'context')}
        >
          <TabsList>
            <TabsTrigger value='activity'>真实运行（线上账本）</TabsTrigger>
            <TabsTrigger value='evals'>评测体系（标准考题）</TabsTrigger>
            <TabsTrigger value='context'>DSH 上下文</TabsTrigger>
          </TabsList>

          <TabsContent value='activity'>
            {activityQuery.isError ? (
              <div className='mb-3 flex items-center justify-between rounded-md border border-destructive/40 bg-destructive/5 px-3 py-2 text-xs text-destructive'>
                <span>
                  加载运行账本失败：{friendlyErrorMessage(activityQuery.error)}
                </span>
                <Button
                  size='sm'
                  variant='outline'
                  onClick={() => void activityQuery.refetch()}
                >
                  重试
                </Button>
              </div>
            ) : null}
            <ActivityWorkbench
              act={activityQuery.data}
              actQ={actQ}
              setActQ={setActQ}
              actKind={actKind}
              setActKind={setActKind}
              actStatus={actStatus}
              setActStatus={setActStatus}
              actPage={actPage}
              setActPage={setActPage}
              actSize={actSize}
              setActSize={setActSize}
              onNavigateDetail={(path) => navigate({ to: path })}
            />
          </TabsContent>

          <TabsContent value='evals'>
            {evalsQuery.isError ? (
              <div className='mb-3 flex items-center justify-between rounded-md border border-destructive/40 bg-destructive/5 px-3 py-2 text-xs text-destructive'>
                <span>
                  加载评测数据失败：{friendlyErrorMessage(evalsQuery.error)}
                </span>
                <Button
                  size='sm'
                  variant='outline'
                  onClick={() => void evalsQuery.refetch()}
                >
                  重试
                </Button>
              </div>
            ) : null}
            <EvalWorkbench
              ev={evalsQuery.data}
              evalQ={evalQ}
              setEvalQ={setEvalQ}
              evalCategory={evalCategory}
              setEvalCategory={setEvalCategory}
              evalMode={evalMode}
              setEvalMode={setEvalMode}
              evalStatus={evalStatus}
              setEvalStatus={setEvalStatus}
              evalRunId={evalRunId}
              setEvalRunId={setEvalRunId}
              evalPage={evalPage}
              setEvalPage={setEvalPage}
              evalSize={evalSize}
              setEvalSize={setEvalSize}
              hideUnrun={hideUnrun}
              setHideUnrun={setHideUnrun}
              isRunningMutation={runEvalMutation.isPending}
              onRunEval={(mode) => runEvalMutation.mutate(mode)}
            />
          </TabsContent>

          <TabsContent value='context'>
            <ContextWorkbench />
          </TabsContent>
        </Tabs>
      </Main>
    </>
  )
}
