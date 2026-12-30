import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Link, useNavigate } from '@tanstack/react-router'
import {
  Activity,
  ArrowRight,
  CheckCircle2,
  FlaskConical,
  RefreshCw,
  Rocket,
  Server,
  ShieldAlert,
  Sparkles,
  XCircle,
} from 'lucide-react'
import { toast } from 'sonner'
import { AppHeader } from '@/components/layout/app-header'
import { Main } from '@/components/layout/main'
import { PageHeader } from '@/components/page-header'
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
  const navigate = useNavigate()

  const { data, isLoading, refetch } = useQuery({
    queryKey: ['ops-overview'],
    queryFn: () => api.getOpsOverview(),
  })

  const projectsQ = useQuery({
    queryKey: ['studio-projects'],
    queryFn: () => api.listStudioProjects(),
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

  const quickBootstrapMut = useMutation({
    mutationFn: async () => {
      const existingSvcs = (await api.listOpsServices()).services
      const existingStore = existingSvcs.find((s) => s.name === 'store')
      let svc = existingStore
      if (!svc) {
        svc = await api.createOpsService({
          name: 'store',
          workspace_path: 'D:\\Project\\JAgent_store',
          compose_file: 'docker-compose.yml',
          base_url: 'http://127.0.0.1:8100',
          health_url: 'http://127.0.0.1:8100/healthz',
          openapi_url: 'http://127.0.0.1:8100/api/schema/',
          runtime_mode: 'local_process',
          port: 8100,
        })
      }
      const projects = (await api.listStudioProjects()).projects
      let proj = projects.find(
        (p) => p.id === svc.api_project_id || p.name === 'JAgent Store'
      )
      if (!proj) {
        proj = await api.createStudioProject({
          name: 'JAgent Store',
          base_url: 'http://127.0.0.1:8100',
          service_id: svc.service_id,
        })
      }
      if (!svc.api_project_id) {
        await api.updateOpsService(svc.service_id, {
          name: svc.name,
          workspace_path: svc.workspace_path,
          compose_file: svc.compose_file,
          base_url: svc.base_url,
          health_url: svc.health_url,
          openapi_url: svc.openapi_url,
          api_project_id: proj.id,
          sla_latency_ms: svc.sla_latency_ms,
          runtime_mode: svc.runtime_mode ?? 'local_process',
          port: svc.port ?? 8100,
        })
      }
      return { svc, proj }
    },
    onSuccess: () => {
      toast.success(
        '已一键导入 JAgent Store 示例服务与 API 验真项目，请前往运维中心部署启动！'
      )
      void qc.invalidateQueries({ queryKey: ['ops-overview'] })
      void qc.invalidateQueries({ queryKey: ['ops-services'] })
      void qc.invalidateQueries({ queryKey: ['studio-projects'] })
      void navigate({ to: '/ops' })
    },
    onError: (err) => toast.error(friendlyErrorMessage(err)),
  })

  const servicesTotal = data?.services_total ?? 0
  const projectsTotal = projectsQ.data?.projects.length ?? 0
  const signalsTotal = data?.recent_api_signals.length ?? 0

  return (
    <>
      <AppHeader />
      <Main fluid className='space-y-6'>
        <PageHeader
          title='指挥总览'
          description='API 验真与 AIOps 运维双核控制面实时状态'
          actions={
            <div className='flex items-center gap-2'>
              <Button
                variant='outline'
                size='sm'
                onClick={() => void refetch()}
              >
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
          }
        />

        <Card className='border-primary/20 bg-primary/5'>
          <CardHeader className='flex flex-row flex-wrap items-center justify-between gap-2 pb-3'>
            <div>
              <CardTitle className='flex items-center gap-2 text-base'>
                <Sparkles className='text-primary h-4 w-4' />3 步快速上手指南
              </CardTitle>
              <CardDescription>
                从零部署被测服务、自动生成全链路接口用例并完成 AIOps 闭环巡检
              </CardDescription>
            </div>
            <Button
              size='sm'
              disabled={quickBootstrapMut.isPending}
              onClick={() => quickBootstrapMut.mutate()}
            >
              <Rocket className='mr-1.5 h-4 w-4' />
              {quickBootstrapMut.isPending
                ? '导入中...'
                : '一键导入 JAgent Store 示例'}
            </Button>
          </CardHeader>
          <CardContent className='grid gap-3 md:grid-cols-3'>
            <Link
              to='/ops'
              className='bg-background hover:border-primary/50 flex items-start justify-between rounded-lg border p-3 transition-colors'
            >
              <div className='space-y-1'>
                <div className='flex items-center gap-1.5 text-sm font-medium'>
                  {servicesTotal > 0 ? (
                    <CheckCircle2 className='h-4 w-4 text-emerald-500' />
                  ) : (
                    <Badge variant='outline'>1</Badge>
                  )}
                  注册并部署被测服务
                </div>
                <p className='text-muted-foreground text-xs'>
                  在运维中心选择「本地进程」或「Docker」一键拉起服务并探活
                </p>
              </div>
              <ArrowRight className='text-muted-foreground mt-0.5 h-4 w-4 shrink-0' />
            </Link>

            <Link
              to='/api-studio'
              className='bg-background hover:border-primary/50 flex items-start justify-between rounded-lg border p-3 transition-colors'
            >
              <div className='space-y-1'>
                <div className='flex items-center gap-1.5 text-sm font-medium'>
                  {projectsTotal > 0 ? (
                    <CheckCircle2 className='h-4 w-4 text-emerald-500' />
                  ) : (
                    <Badge variant='outline'>2</Badge>
                  )}
                  导入 OpenAPI 并生成用例
                </div>
                <p className='text-muted-foreground text-xs'>
                  配置 BYO-LLM 模型密钥，导入 Schema 并生成 4 维接口测试用例
                </p>
              </div>
              <ArrowRight className='text-muted-foreground mt-0.5 h-4 w-4 shrink-0' />
            </Link>

            <Link
              to='/ops'
              className='bg-background hover:border-primary/50 flex items-start justify-between rounded-lg border p-3 transition-colors'
            >
              <div className='space-y-1'>
                <div className='flex items-center gap-1.5 text-sm font-medium'>
                  {signalsTotal > 0 ? (
                    <CheckCircle2 className='h-4 w-4 text-emerald-500' />
                  ) : (
                    <Badge variant='outline'>3</Badge>
                  )}
                  受控验真与故障根因调查
                </div>
                <p className='text-muted-foreground text-xs'>
                  审批写操作完成发版验真，异常信号自动汇入运维中心调查自愈
                </p>
              </div>
              <ArrowRight className='text-muted-foreground mt-0.5 h-4 w-4 shrink-0' />
            </Link>
          </CardContent>
        </Card>

        <div className='grid gap-4 md:grid-cols-3'>
          <Card>
            <CardHeader className='flex flex-row items-center justify-between pb-2'>
              <CardTitle className='text-sm font-medium'>纳管服务</CardTitle>
              <Server className='text-muted-foreground h-4 w-4' />
            </CardHeader>
            <CardContent>
              <div className='text-2xl font-bold'>
                {isLoading ? '-' : servicesTotal}
              </div>
              <p className='text-muted-foreground text-xs'>
                支持本地进程与 Docker Compose 双运行时探活
              </p>
            </CardContent>
          </Card>

          <Card>
            <CardHeader className='flex flex-row items-center justify-between pb-2'>
              <CardTitle className='text-sm font-medium'>
                待审批 Runbook
              </CardTitle>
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
                <div className='flex items-center justify-between rounded-md border border-dashed p-3 text-sm'>
                  <span className='text-muted-foreground'>
                    暂无待审批 Runbook
                  </span>
                  <Button size='sm' variant='outline' asChild>
                    <Link to='/ops'>去触发运维任务</Link>
                  </Button>
                </div>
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
                <div className='flex items-center justify-between rounded-md border border-dashed p-3 text-sm'>
                  <span className='text-muted-foreground'>
                    暂无 API 验真回传信号
                  </span>
                  <Button size='sm' variant='outline' asChild>
                    <Link to='/api-studio'>去执行接口验真</Link>
                  </Button>
                </div>
              ) : (
                data?.recent_api_signals.map((sig) => (
                  <div
                    key={sig.signal_id}
                    className='flex items-center justify-between rounded-md border p-2.5 text-sm'
                  >
                    <span>{sig.summary}</span>
                    <Badge
                      variant={
                        sig.severity === 'critical'
                          ? 'destructive'
                          : 'secondary'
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
      </Main>
    </>
  )
}
