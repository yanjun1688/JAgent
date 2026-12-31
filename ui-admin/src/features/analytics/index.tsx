import { useState } from 'react'
import { useNavigate } from '@tanstack/react-router'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { BarChart3, RefreshCw } from 'lucide-react'
import { api, friendlyErrorMessage } from '@/lib/jagent'
import { AppHeader } from '@/components/layout/app-header'
import { Main } from '@/components/layout/main'
import { Button } from '@/components/ui/button'
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs'
import { ActivityWorkbench } from './activity-workbench'
import { ContextWorkbench } from './context-workbench'

export function AnalyticsPage() {
  const navigate = useNavigate()
  const [tab, setTab] = useState<'activity' | 'context'>('activity')

  // Tab 1: 真实运行过滤与分页状态
  const [actQ, setActQ] = useState('')
  const [actKind, setActKind] = useState('all')
  const [actStatus, setActStatus] = useState('all')
  const [actPage, setActPage] = useState(1)
  const [actSize, setActSize] = useState(20)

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
              else void queryClient.invalidateQueries({ queryKey: ['context-sessions'] })
            }}
          >
            <RefreshCw className='size-3.5' />
            刷新
          </Button>
        </div>

        <Tabs
          value={tab}
          onValueChange={(v) => setTab(v as 'activity' | 'context')}
        >
          <TabsList>
            <TabsTrigger value='activity'>真实运行（线上账本）</TabsTrigger>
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

          <TabsContent value='context'>
            <ContextWorkbench />
          </TabsContent>
        </Tabs>
      </Main>
    </>
  )
}
