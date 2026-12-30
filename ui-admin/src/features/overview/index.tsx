import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Link } from '@tanstack/react-router'
import {
  Activity,
  CheckCircle2,
  FlaskConical,
  RefreshCw,
  Server,
  ShieldAlert,
  XCircle,
} from 'lucide-react'
import { toast } from 'sonner'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from '@/components/ui/card'
import { api, friendlyErrorMessage } from '@/lib/jagent'

export function CommandOverview() {
  const qc = useQueryClient()
  const { data, isLoading, refetch } = useQuery({
    queryKey: ['ops-overview'],
    queryFn: () => api.getOpsOverview(),
  })

  const decideMut = useMutation({
    mutationFn: ({
      execId,
      decision,
    }: {
      execId: string
      decision: 'approve' | 'reject'
    }) => api.decideOpsExecution(execId, decision, '从总览快捷审批'),
    onSuccess: () => {
      toast.success('审批状态已更新')
      void qc.invalidateQueries({ queryKey: ['ops-overview'] })
    },
    onError: (err) => toast.error(friendlyErrorMessage(err)),
  })

  return (
    <div className='space-y-6 p-6'>
      <div className='flex flex-wrap items-center justify-between gap-3'>
        <div>
          <h1 className='text-2xl font-semibold tracking-tight'>指挥总览</h1>
          <p className='text-muted-foreground text-sm'>
            API 验真与 AIOps 运维双核控制面实时状态
          </p>
        </div>
        <div className='flex items-center gap-2'>
          <Button variant='outline' size='sm' onClick={() => void refetch()}>
            <RefreshCw className='mr-1.5 h-4 w-4' />
            刷新
          </Button>
          <Button size='sm' asChild>
            <Link to='/ops'>进入运维中心</Link>
          </Button>
          <Button variant='secondary' size='sm' asChild>
            <Link to='/api-studio'>进入 API 验真</Link>
          </Button>
        </div>
      </div>

      <div className='grid gap-4 md:grid-cols-3'>
        <Card>
          <CardHeader className='flex flex-row items-center justify-between pb-2'>
            <CardTitle className='text-sm font-medium'>纳管服务</CardTitle>
            <Server className='text-muted-foreground h-4 w-4' />
          </CardHeader>
          <CardContent>
            <div className='text-2xl font-bold'>
              {isLoading ? '-' : (data?.services_total ?? 0)}
            </div>
            <p className='text-muted-foreground text-xs'>
              支持 Docker Compose 生命周期与 SLA 探活
            </p>
          </CardContent>
        </Card>

        <Card>
          <CardHeader className='flex flex-row items-center justify-between pb-2'>
            <CardTitle className='text-sm font-medium'>待审批 Runbook</CardTitle>
            <Activity className='text-muted-foreground h-4 w-4' />
          </CardHeader>
          <CardContent>
            <div className='text-2xl font-bold'>
              {isLoading ? '-' : (data?.pending_approvals_count ?? 0)}
            </div>
            <p className='text-muted-foreground text-xs'>
              MEDIUM / HIGH 风险操作强制人机确认门禁
            </p>
          </CardContent>
        </Card>

        <Card>
          <CardHeader className='flex flex-row items-center justify-between pb-2'>
            <CardTitle className='text-sm font-medium'>活跃故障单</CardTitle>
            <ShieldAlert className='text-muted-foreground h-4 w-4' />
          </CardHeader>
          <CardContent>
            <div className='text-2xl font-bold'>
              {isLoading ? '-' : (data?.active_incidents_count ?? 0)}
            </div>
            <p className='text-muted-foreground text-xs'>
              非确定性根因调查与证据时间线追踪
            </p>
          </CardContent>
        </Card>
      </div>

      <div className='grid gap-4 lg:grid-cols-2'>
        <Card>
          <CardHeader>
            <CardTitle className='text-base'>待审批运维操作</CardTitle>
            <CardDescription>
              所有高风险变更均需人工核验影响面与回滚路径
            </CardDescription>
          </CardHeader>
          <CardContent className='space-y-3'>
            {(data?.pending_approvals ?? []).length === 0 ? (
              <p className='text-muted-foreground text-sm'>暂无待审批 Runbook</p>
            ) : (
              data?.pending_approvals.map((item) => (
                <div
                  key={item.exec_id}
                  className='flex items-center justify-between rounded-md border p-3'
                >
                  <div className='space-y-1'>
                    <div className='flex items-center gap-2'>
                      <span className='font-medium'>{item.runbook_id}</span>
                      <Badge variant='outline'>{item.risk_level}</Badge>
                    </div>
                    <p className='text-muted-foreground text-xs'>
                      {item.impact_summary}
                    </p>
                  </div>
                  <div className='flex items-center gap-1.5'>
                    <Button
                      size='sm'
                      variant='outline'
                      disabled={decideMut.isPending}
                      onClick={() =>
                        decideMut.mutate({
                          execId: item.exec_id,
                          decision: 'reject',
                        })
                      }
                    >
                      <XCircle className='mr-1 h-3.5 w-3.5' />
                      拒绝
                    </Button>
                    <Button
                      size='sm'
                      disabled={decideMut.isPending}
                      onClick={() =>
                        decideMut.mutate({
                          execId: item.exec_id,
                          decision: 'approve',
                        })
                      }
                    >
                      <CheckCircle2 className='mr-1 h-3.5 w-3.5' />
                      批准
                    </Button>
                  </div>
                </div>
              ))
            )}
          </CardContent>
        </Card>

        <Card>
          <CardHeader>
            <CardTitle className='flex items-center gap-2 text-base'>
              <FlaskConical className='h-4 w-4' />
              最近 API 验真信号
            </CardTitle>
            <CardDescription>
              API 验真结果实时回传运维中心信号流
            </CardDescription>
          </CardHeader>
          <CardContent className='space-y-2.5'>
            {(data?.recent_api_signals ?? []).length === 0 ? (
              <p className='text-muted-foreground text-sm'>
                暂无 API 验真回传信号
              </p>
            ) : (
              data?.recent_api_signals.map((sig) => (
                <div
                  key={sig.signal_id}
                  className='flex items-center justify-between rounded-md border p-2.5 text-sm'
                >
                  <span>{sig.summary}</span>
                  <Badge
                    variant={
                      sig.severity === 'critical' ? 'destructive' : 'secondary'
                    }
                  >
                    {sig.severity}
                  </Badge>
                </div>
              ))
            )}
          </CardContent>
        </Card>
      </div>
    </div>
  )
}
