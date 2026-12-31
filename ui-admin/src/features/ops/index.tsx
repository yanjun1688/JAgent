import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useNavigate } from '@tanstack/react-router'
import {
  Activity,
  AlertTriangle,
  CheckCircle2,
  ChevronDown,
  ChevronUp,
  FlaskConical,
  Play,
  Plus,
  Rocket,
  Search,
  Server,
  ShieldAlert,
  Trash2,
  XCircle,
} from 'lucide-react'
import { toast } from 'sonner'
import { AppHeader } from '@/components/layout/app-header'
import { Main } from '@/components/layout/main'
import { PageHeader } from '@/components/page-header'
import { UsageGuideCard } from '@/components/usage-guide-card'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from '@/components/ui/card'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select'
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs'
import {
  type OpsDriftResult,
  type OpsInspectResult,
  type OpsService,
  api,
  friendlyErrorMessage,
} from '@/lib/jagent'

export function OpsCenter() {
  const qc = useQueryClient()
  const navigate = useNavigate()

  const [svcName, setSvcName] = useState('')
  const [workspacePath, setWorkspacePath] = useState('')
  const [runtimeMode, setRuntimeMode] = useState<'local_process' | 'docker'>(
    'local_process'
  )
  const [port, setPort] = useState('8100')
  const [baseUrl, setBaseUrl] = useState('http://127.0.0.1:8100')
  const [healthUrl, setHealthUrl] = useState('http://127.0.0.1:8100/healthz')
  const [openapiUrl, setOpenapiUrl] = useState(
    'http://127.0.0.1:8100/api/schema/'
  )

  const [selectedServiceId, setSelectedServiceId] = useState('')
  const [selectedRunbookId, setSelectedRunbookId] = useState('deploy_compose')
  const [execCommand, setExecCommand] = useState('seed_demo')
  const [expandedExecId, setExpandedExecId] = useState('')
  const [incidentServiceId, setIncidentServiceId] = useState('')
  const [incidentTitle, setIncidentTitle] = useState('')
  const [lastInspect, setLastInspect] = useState<OpsInspectResult | null>(null)
  const [lastDrift, setLastDrift] = useState<OpsDriftResult | null>(null)

  const servicesQ = useQuery({
    queryKey: ['ops-services'],
    queryFn: () => api.listOpsServices(),
  })
  const runbooksQ = useQuery({
    queryKey: ['ops-runbooks'],
    queryFn: () => api.listOpsRunbooks(),
  })
  const executionsQ = useQuery({
    queryKey: ['ops-executions'],
    queryFn: () => api.listOpsExecutions(),
  })
  const incidentsQ = useQuery({
    queryKey: ['ops-incidents'],
    queryFn: () => api.listOpsIncidents(),
  })

  const services = servicesQ.data?.services ?? []
  const activeServiceId = selectedServiceId || services[0]?.service_id || ''
  const activeIncidentServiceId =
    incidentServiceId || services[0]?.service_id || ''
  const serviceNameMap = new Map(services.map((s) => [s.service_id, s.name]))

  const signalsQ = useQuery({
    queryKey: ['ops-signals', activeServiceId],
    queryFn: () => api.listOpsSignals(activeServiceId),
    enabled: Boolean(activeServiceId),
  })

  const refreshAll = () => {
    void qc.invalidateQueries({ queryKey: ['ops-services'] })
    void qc.invalidateQueries({ queryKey: ['ops-executions'] })
    void qc.invalidateQueries({ queryKey: ['ops-incidents'] })
    void qc.invalidateQueries({ queryKey: ['ops-signals'] })
    void qc.invalidateQueries({ queryKey: ['ops-overview'] })
  }

  const fillStoreExample = () => {
    setSvcName('store')
    setWorkspacePath('D:\\Project\\JAgent_store')
    setRuntimeMode('local_process')
    setPort('8100')
    setBaseUrl('http://127.0.0.1:8100')
    setHealthUrl('http://127.0.0.1:8100/healthz')
    setOpenapiUrl('http://127.0.0.1:8100/api/schema/')
  }

  const createSvcMut = useMutation({
    mutationFn: () =>
      api.createOpsService({
        name: svcName.trim(),
        workspace_path: workspacePath.trim(),
        runtime_mode: runtimeMode,
        port: Number(port) || 8100,
        base_url: baseUrl.trim(),
        health_url: healthUrl.trim(),
        openapi_url: openapiUrl.trim(),
      }),
    onSuccess: (svc) => {
      toast.success(`服务「${svc.name}」已注册`)
      setSvcName('')
      setWorkspacePath('')
      setSelectedServiceId(svc.service_id)
      refreshAll()
    },
    onError: (err) => toast.error(friendlyErrorMessage(err)),
  })

  const deleteSvcMut = useMutation({
    mutationFn: (id: string) => api.deleteOpsService(id),
    onSuccess: () => {
      toast.success('服务已移除')
      refreshAll()
    },
    onError: (err) => toast.error(friendlyErrorMessage(err)),
  })

  const linkApiStudioMut = useMutation({
    mutationFn: async (svc: OpsService) => {
      if (!svc.api_project_id) {
        const proj = await api.createStudioProject({
          name: svc.name,
          base_url: svc.base_url,
          service_id: svc.service_id,
        })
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
    },
    onSuccess: () => {
      refreshAll()
      void qc.invalidateQueries({ queryKey: ['studio-projects'] })
      void navigate({ to: '/api-studio' })
    },
    onError: (err) => toast.error(friendlyErrorMessage(err)),
  })

  const inspectMut = useMutation({
    mutationFn: (id: string) => api.inspectOpsService(id),
    onSuccess: (res) => {
      setLastInspect(res)
      toast[res.healthy ? 'success' : 'error'](
        res.healthy ? '健康巡检通过' : '巡检发现异常（请检查服务是否已启动）'
      )
      refreshAll()
    },
    onError: (err) => toast.error(friendlyErrorMessage(err)),
  })

  const driftMut = useMutation({
    mutationFn: (id: string) => api.checkOpsDrift(id),
    onSuccess: (res) => {
      setLastDrift(res)
      toast[res.has_drift ? 'warning' : 'success'](
        res.has_drift ? '检测到契约漂移' : 'OpenAPI 契约与基线一致'
      )
      refreshAll()
    },
    onError: (err) => toast.error(friendlyErrorMessage(err)),
  })

  const triggerRbMut = useMutation({
    mutationFn: () =>
      api.triggerOpsExecution({
        service_id: activeServiceId,
        runbook_id: selectedRunbookId,
        params:
          selectedRunbookId === 'exec_container_cmd'
            ? { service: 'api', command: execCommand }
            : {},
      }),
    onSuccess: (ex) => {
      setExpandedExecId(ex.exec_id)
      toast.info(`Runbook ${ex.runbook_id} 状态：${ex.status}`)
      refreshAll()
    },
    onError: (err) => toast.error(friendlyErrorMessage(err)),
  })

  const decideRbMut = useMutation({
    mutationFn: ({
      execId,
      decision,
    }: {
      execId: string
      decision: 'approve' | 'reject'
    }) => api.decideOpsExecution(execId, decision),
    onSuccess: (ex) => {
      setExpandedExecId(ex.exec_id)
      toast.success(`执行单 ${ex.exec_id} 已更新为 ${ex.status}`)
      refreshAll()
    },
    onError: (err) => toast.error(friendlyErrorMessage(err)),
  })

  const createIncMut = useMutation({
    mutationFn: () =>
      api.createOpsIncident({
        service_id: activeIncidentServiceId,
        title: incidentTitle.trim(),
        severity: 'critical',
      }),
    onSuccess: () => {
      toast.success('故障单已创建')
      setIncidentTitle('')
      refreshAll()
    },
    onError: (err) => toast.error(friendlyErrorMessage(err)),
  })

  const investigateMut = useMutation({
    mutationFn: (id: string) => api.investigateOpsIncident(id),
    onSuccess: () => {
      toast.success('根因调查与证据时间线已生成')
      refreshAll()
    },
    onError: (err) => toast.error(friendlyErrorMessage(err)),
  })

  const remediateMut = useMutation({
    mutationFn: (id: string) => api.remediateOpsIncident(id),
    onSuccess: () => {
      toast.info('自愈提案已转交 Runbook 引擎审批队列')
      refreshAll()
    },
    onError: (err) => toast.error(friendlyErrorMessage(err)),
  })

  const resolveMut = useMutation({
    mutationFn: (id: string) => api.resolveOpsIncident(id),
    onSuccess: () => {
      toast.success('故障已标记解决')
      refreshAll()
    },
    onError: (err) => toast.error(friendlyErrorMessage(err)),
  })

  const deleteIncMut = useMutation({
    mutationFn: (id: string) => api.deleteOpsIncident(id),
    onSuccess: () => {
      toast.success('故障单已删除')
      refreshAll()
    },
    onError: (err) => toast.error(friendlyErrorMessage(err)),
  })

  return (
    <>
      <AppHeader />
      <Main fluid className='space-y-6'>
        <PageHeader
          title='AIOps 运维中心'
          description='双引擎架构：确定性 Runbook 审批执行（支持本地进程 / Docker）+ 非确定性故障调查与前瞻巡检'
        />
        <UsageGuideCard
          title='如何使用运维中心'
          steps={[
            '在“纳管服务”中注册目标服务的目录、启动方式（本地进程 / Docker）与健康检查地址。',
            '点击“巡检”或“漂移检测”可主动探测服务状态与契约一致性；高危运维动作会进入审批流确认后执行。',
            '发生异常时创建故障单并触发“AI 调查”，系统会聚合日志与指标给出根因定位与自愈建议。',
          ]}
          defaultOpen={false}
        />

        <Tabs defaultValue='services' className='space-y-4'>
          <TabsList>
            <TabsTrigger value='services'>1. 服务与巡检</TabsTrigger>
            <TabsTrigger value='runbooks'>2. Runbook 与审批</TabsTrigger>
            <TabsTrigger value='incidents'>3. 故障调查 (Incident)</TabsTrigger>
          </TabsList>

          <TabsContent value='services' className='space-y-4'>
            <Card>
              <CardHeader className='flex flex-row flex-wrap items-center justify-between gap-2'>
                <div>
                  <CardTitle className='text-base'>注册被管服务</CardTitle>
                  <CardDescription>
                    支持本地进程（无 Docker 环境推荐）或 Docker Compose 工作区
                  </CardDescription>
                </div>
                <Button
                  size='sm'
                  variant='outline'
                  onClick={fillStoreExample}
                >
                  <Rocket className='mr-1.5 h-3.5 w-3.5' />
                  一键填入 JAgent Store 示例
                </Button>
              </CardHeader>
              <CardContent className='grid gap-3 md:grid-cols-3'>
                <div className='space-y-1'>
                  <Label>服务名称</Label>
                  <Input
                    placeholder='例如：store'
                    value={svcName}
                    onChange={(e) => setSvcName(e.target.value)}
                  />
                </div>
                <div className='space-y-1'>
                  <Label>工作区路径</Label>
                  <Input
                    placeholder='例如：D:\Project\JAgent_store'
                    value={workspacePath}
                    onChange={(e) => setWorkspacePath(e.target.value)}
                  />
                </div>
                <div className='space-y-1'>
                  <Label>运行模式</Label>
                  <Select
                    value={runtimeMode}
                    onValueChange={(v) =>
                      setRuntimeMode(v as 'local_process' | 'docker')
                    }
                  >
                    <SelectTrigger>
                      <SelectValue />
                    </SelectTrigger>
                    <SelectContent>
                      <SelectItem value='local_process'>
                        本地进程 (Python/Django)
                      </SelectItem>
                      <SelectItem value='docker'>
                        Docker Compose 容器
                      </SelectItem>
                    </SelectContent>
                  </Select>
                </div>
                <div className='space-y-1'>
                  <Label>Base URL</Label>
                  <Input
                    value={baseUrl}
                    onChange={(e) => setBaseUrl(e.target.value)}
                  />
                </div>
                <div className='space-y-1'>
                  <Label>健康检查 URL</Label>
                  <Input
                    value={healthUrl}
                    onChange={(e) => setHealthUrl(e.target.value)}
                  />
                </div>
                <div className='space-y-1'>
                  <Label>OpenAPI Schema URL</Label>
                  <Input
                    value={openapiUrl}
                    onChange={(e) => setOpenapiUrl(e.target.value)}
                  />
                </div>
                <div className='space-y-1'>
                  <Label>服务端口</Label>
                  <Input
                    value={port}
                    onChange={(e) => setPort(e.target.value)}
                  />
                </div>
                <div className='flex items-end md:col-span-2'>
                  <Button
                    disabled={
                      createSvcMut.isPending ||
                      !svcName.trim() ||
                      !workspacePath.trim()
                    }
                    onClick={() => createSvcMut.mutate()}
                  >
                    <Plus className='mr-1.5 h-4 w-4' />
                    注册服务
                  </Button>
                </div>
              </CardContent>
            </Card>

            <div className='grid gap-4 lg:grid-cols-2'>
              <Card>
                <CardHeader>
                  <CardTitle className='text-base'>服务目录</CardTitle>
                </CardHeader>
                <CardContent className='space-y-3'>
                  {services.length === 0 ? (
                    <div className='text-muted-foreground rounded-md border border-dashed p-4 text-center text-xs'>
                      暂无已注册服务。请先在上方填写或点击「一键填入 JAgent
                      Store 示例」注册服务。
                    </div>
                  ) : (
                    services.map((svc) => (
                      <div
                        key={svc.service_id}
                        className='flex flex-wrap items-center justify-between gap-2 rounded-md border p-3'
                      >
                        <div>
                          <div className='flex items-center gap-2 font-medium'>
                            <Server className='h-4 w-4' />
                            {svc.name}
                            <Badge variant='secondary' className='text-[10px]'>
                              {svc.runtime_mode === 'local_process'
                                ? '本地进程'
                                : 'Docker'}
                            </Badge>
                          </div>
                          <p className='text-muted-foreground text-xs'>
                            {svc.workspace_path}
                          </p>
                          <p className='text-muted-foreground text-xs'>
                            {svc.health_url || svc.base_url}
                          </p>
                        </div>
                        <div className='flex flex-wrap items-center gap-1.5'>
                          <Button
                            size='sm'
                            variant='outline'
                            onClick={() => inspectMut.mutate(svc.service_id)}
                          >
                            <Activity className='mr-1 h-3.5 w-3.5' />
                            巡检
                          </Button>
                          <Button
                            size='sm'
                            variant='outline'
                            onClick={() => driftMut.mutate(svc.service_id)}
                          >
                            契约漂移
                          </Button>
                          <Button
                            size='sm'
                            variant='secondary'
                            disabled={linkApiStudioMut.isPending}
                            onClick={() => linkApiStudioMut.mutate(svc)}
                          >
                            <FlaskConical className='mr-1 h-3.5 w-3.5' />
                            API 验真
                          </Button>
                          <Button
                            size='sm'
                            variant='ghost'
                            onClick={() => {
                              if (
                                window.confirm(
                                  `确认移除服务「${svc.name}」吗？`
                                )
                              ) {
                                deleteSvcMut.mutate(svc.service_id)
                              }
                            }}
                          >
                            <Trash2 className='h-3.5 w-3.5 text-red-500' />
                          </Button>
                        </div>
                      </div>
                    ))
                  )}
                  {lastInspect && (
                    <div className='bg-muted/30 rounded-md border p-3 text-xs'>
                      <div className='font-medium'>
                        最近巡检：{lastInspect.healthy ? '健康' : '异常'} |
                        前瞻风险：
                        {lastInspect.forecast.at_risk ? '预警' : '正常'}（
                        {lastInspect.forecast.reason}）
                      </div>
                    </div>
                  )}
                  {lastDrift && (
                    <div className='bg-muted/30 rounded-md border p-3 text-xs'>
                      契约漂移：{lastDrift.has_drift ? '发现差异' : '一致'}
                      （线上 {lastDrift.live_count} 接口）
                    </div>
                  )}
                </CardContent>
              </Card>

              <Card>
                <CardHeader>
                  <CardTitle className='text-base'>实时信号流</CardTitle>
                </CardHeader>
                <CardContent className='space-y-2'>
                  {(signalsQ.data?.signals ?? []).length === 0 ? (
                    <div className='text-muted-foreground rounded-md border border-dashed p-4 text-center text-xs'>
                      暂无信号。触发「巡检」、执行 Runbook 或运行 API
                      验真后，信号将实时汇入此处。
                    </div>
                  ) : (
                    (signalsQ.data?.signals ?? []).slice(0, 10).map((sig) => (
                      <div
                        key={sig.signal_id}
                        className='flex items-center justify-between rounded-md border p-2 text-xs'
                      >
                        <div>
                          <Badge variant='outline' className='mr-2'>
                            {sig.source}
                          </Badge>
                          <span>{sig.summary}</span>
                        </div>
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
          </TabsContent>

          <TabsContent value='runbooks' className='space-y-4'>
            <Card>
              <CardHeader>
                <CardTitle className='text-base'>触发确定性 Runbook</CardTitle>
                <CardDescription>
                  LOW 风险只读操作自动执行；MEDIUM / HIGH
                  风险变更将挂起等待人工审批
                </CardDescription>
              </CardHeader>
              <CardContent className='flex flex-wrap items-end gap-3'>
                <div className='w-56 space-y-1'>
                  <Label>目标服务</Label>
                  <Select
                    value={activeServiceId}
                    onValueChange={setSelectedServiceId}
                  >
                    <SelectTrigger>
                      <SelectValue placeholder='请先注册服务' />
                    </SelectTrigger>
                    <SelectContent>
                      {services.map((s) => (
                        <SelectItem key={s.service_id} value={s.service_id}>
                          {s.name}
                        </SelectItem>
                      ))}
                    </SelectContent>
                  </Select>
                </div>
                <div className='w-72 space-y-1'>
                  <Label>版本化 Runbook</Label>
                  <Select
                    value={selectedRunbookId}
                    onValueChange={setSelectedRunbookId}
                  >
                    <SelectTrigger>
                      <SelectValue />
                    </SelectTrigger>
                    <SelectContent>
                      {(runbooksQ.data?.runbooks ?? []).map((rb) => (
                        <SelectItem key={rb.runbook_id} value={rb.runbook_id}>
                          {rb.title} ({rb.risk_level})
                        </SelectItem>
                      ))}
                    </SelectContent>
                  </Select>
                </div>
                {selectedRunbookId === 'exec_container_cmd' && (
                  <div className='w-48 space-y-1'>
                    <Label>白名单命令</Label>
                    <Select value={execCommand} onValueChange={setExecCommand}>
                      <SelectTrigger>
                        <SelectValue />
                      </SelectTrigger>
                      <SelectContent>
                        <SelectItem value='migrate'>
                          manage.py migrate
                        </SelectItem>
                        <SelectItem value='seed_demo'>
                          manage.py seed_demo
                        </SelectItem>
                        <SelectItem value='check'>manage.py check</SelectItem>
                      </SelectContent>
                    </Select>
                  </div>
                )}
                <Button
                  disabled={!activeServiceId || triggerRbMut.isPending}
                  onClick={() => triggerRbMut.mutate()}
                >
                  <Play className='mr-1.5 h-4 w-4' />
                  执行 Runbook
                </Button>
              </CardContent>
            </Card>

            <Card>
              <CardHeader>
                <CardTitle className='text-base'>执行与审批队列</CardTitle>
              </CardHeader>
              <CardContent className='space-y-3'>
                {(executionsQ.data?.executions ?? []).length === 0 ? (
                  <div className='text-muted-foreground rounded-md border border-dashed p-4 text-center text-xs'>
                    暂无 Runbook 执行记录。请在上方选择服务与 Runbook 发起执行。
                  </div>
                ) : (
                  (executionsQ.data?.executions ?? []).map((ex) => {
                    const expanded = expandedExecId === ex.exec_id
                    return (
                      <div
                        key={ex.exec_id}
                        className='space-y-2 rounded-md border p-3'
                      >
                        <div className='flex flex-wrap items-center justify-between gap-2'>
                          <div className='flex flex-wrap items-center gap-2'>
                            <span className='font-medium'>{ex.runbook_id}</span>
                            <Badge variant='secondary'>
                              {serviceNameMap.get(ex.service_id) ??
                                ex.service_id}
                            </Badge>
                            <Badge variant='outline'>
                              风险: {ex.risk_level}
                            </Badge>
                            <Badge>{ex.status}</Badge>
                          </div>
                          <div className='flex items-center gap-2'>
                            {ex.status === 'pending_approval' && (
                              <>
                                <Button
                                  size='sm'
                                  variant='outline'
                                  onClick={() =>
                                    decideRbMut.mutate({
                                      execId: ex.exec_id,
                                      decision: 'reject',
                                    })
                                  }
                                >
                                  <XCircle className='mr-1 h-3.5 w-3.5' />
                                  拒绝
                                </Button>
                                <Button
                                  size='sm'
                                  onClick={() =>
                                    decideRbMut.mutate({
                                      execId: ex.exec_id,
                                      decision: 'approve',
                                    })
                                  }
                                >
                                  <CheckCircle2 className='mr-1 h-3.5 w-3.5' />
                                  批准执行
                                </Button>
                              </>
                            )}
                            <Button
                              size='sm'
                              variant='ghost'
                              onClick={() =>
                                setExpandedExecId(expanded ? '' : ex.exec_id)
                              }
                            >
                              {expanded ? (
                                <ChevronUp className='h-4 w-4' />
                              ) : (
                                <ChevronDown className='h-4 w-4' />
                              )}
                              详情
                            </Button>
                          </div>
                        </div>
                        <p className='text-muted-foreground text-xs'>
                          影响面：{ex.impact_summary}
                          {ex.rollback_runbook_id
                            ? ` | 回滚路径：${ex.rollback_runbook_id}`
                            : ''}
                        </p>
                        {ex.error && (
                          <p className='text-destructive text-xs'>{ex.error}</p>
                        )}
                        {expanded &&
                          Object.keys(ex.output || {}).length > 0 && (
                            <pre className='bg-muted/50 max-h-56 overflow-auto rounded p-2.5 text-[11px]'>
                              {JSON.stringify(ex.output, null, 2)}
                            </pre>
                          )}
                      </div>
                    )
                  })
                )}
              </CardContent>
            </Card>
          </TabsContent>

          <TabsContent value='incidents' className='space-y-4'>
            <Card>
              <CardHeader>
                <CardTitle className='text-base'>发起故障单</CardTitle>
              </CardHeader>
              <CardContent className='flex flex-wrap items-end gap-3'>
                <div className='w-56 space-y-1'>
                  <Label>目标服务</Label>
                  <Select
                    value={activeIncidentServiceId}
                    onValueChange={setIncidentServiceId}
                  >
                    <SelectTrigger>
                      <SelectValue placeholder='请先注册服务' />
                    </SelectTrigger>
                    <SelectContent>
                      {services.map((s) => (
                        <SelectItem key={s.service_id} value={s.service_id}>
                          {s.name}
                        </SelectItem>
                      ))}
                    </SelectContent>
                  </Select>
                </div>
                <div className='min-w-60 flex-1 space-y-1'>
                  <Label>故障现象描述</Label>
                  <Input
                    placeholder='例如：/healthz 503 或下单接口超时'
                    value={incidentTitle}
                    onChange={(e) => setIncidentTitle(e.target.value)}
                  />
                </div>
                <Button
                  disabled={
                    !activeIncidentServiceId ||
                    !incidentTitle.trim() ||
                    createIncMut.isPending
                  }
                  onClick={() => createIncMut.mutate()}
                >
                  <AlertTriangle className='mr-1.5 h-4 w-4' />
                  创建故障单
                </Button>
              </CardContent>
            </Card>

            <div className='space-y-4'>
              {(incidentsQ.data?.incidents ?? []).length === 0 ? (
                <div className='text-muted-foreground rounded-md border border-dashed p-6 text-center text-xs'>
                  暂无故障单。当服务异常时，可在此创建故障单并一键触发证据时间线与
                  AI 根因调查。
                </div>
              ) : (
                (incidentsQ.data?.incidents ?? []).map((inc) => (
                  <Card key={inc.incident_id}>
                    <CardHeader className='flex flex-row flex-wrap items-center justify-between gap-2'>
                      <div>
                        <CardTitle className='flex items-center gap-2 text-base'>
                          <ShieldAlert className='h-4 w-4' />
                          {inc.title}
                          <Badge variant='secondary'>
                            {serviceNameMap.get(inc.service_id) ??
                              inc.service_id}
                          </Badge>
                        </CardTitle>
                        <CardDescription>
                          {inc.incident_id} · 模式: {inc.analysis_mode} · 状态:{' '}
                          {inc.status}
                        </CardDescription>
                      </div>
                      <div className='flex flex-wrap items-center gap-2'>
                        <Button
                          size='sm'
                          variant='outline'
                          onClick={() => investigateMut.mutate(inc.incident_id)}
                        >
                          <Search className='mr-1 h-3.5 w-3.5' />
                          根因调查
                        </Button>
                        {inc.status !== 'resolved' &&
                          inc.proposed_runbook?.runbook_id && (
                            <Button
                              size='sm'
                              onClick={() =>
                                remediateMut.mutate(inc.incident_id)
                              }
                            >
                              提交自愈提案 ({inc.proposed_runbook.runbook_id})
                            </Button>
                          )}
                        {inc.status !== 'resolved' && (
                          <Button
                            size='sm'
                            variant='secondary'
                            onClick={() => resolveMut.mutate(inc.incident_id)}
                          >
                            标记解决
                          </Button>
                        )}
                        <Button
                          size='sm'
                          variant='ghost'
                          onClick={() => {
                            if (window.confirm(`确认删除故障单「${inc.title}」吗？`)) {
                              deleteIncMut.mutate(inc.incident_id)
                            }
                          }}
                        >
                          <Trash2 className='h-3.5 w-3.5 text-red-500' />
                        </Button>
                      </div>
                    </CardHeader>
                    <CardContent className='space-y-3 text-sm'>
                      {inc.plain_summary && (
                        <div className='bg-muted/40 rounded-md p-3'>
                          <div className='font-medium'>摘要与影响面</div>
                          <p className='text-xs'>{inc.plain_summary}</p>
                          <p className='text-muted-foreground mt-1 text-xs'>
                            {inc.blast_radius}
                          </p>
                        </div>
                      )}
                      {inc.root_causes.length > 0 && (
                        <div className='space-y-1'>
                          <div className='text-xs font-medium'>
                            根因假设排序
                          </div>
                          {inc.root_causes.map((rc) => (
                            <div
                              key={rc.rank}
                              className='flex items-center justify-between rounded border px-2.5 py-1.5 text-xs'
                            >
                              <span>
                                #{rc.rank} {rc.cause} ({rc.evidence})
                              </span>
                              <Badge variant='outline'>
                                置信度 {Math.round(rc.confidence * 100)}%
                              </Badge>
                            </div>
                          ))}
                        </div>
                      )}
                      {inc.evidence_timeline.length > 0 && (
                        <div className='space-y-1'>
                          <div className='text-xs font-medium'>
                            证据时间线 ({inc.evidence_timeline.length})
                          </div>
                          <div className='max-h-40 space-y-1 overflow-y-auto'>
                            {inc.evidence_timeline.map((ev, idx) => (
                              <div
                                key={idx}
                                className='text-muted-foreground text-xs'
                              >
                                [{ev.source}] ({ev.severity}) {ev.summary}
                              </div>
                            ))}
                          </div>
                        </div>
                      )}
                    </CardContent>
                  </Card>
                ))
              )}
            </div>
          </TabsContent>
        </Tabs>
      </Main>
    </>
  )
}
