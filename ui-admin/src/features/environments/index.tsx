import { useMemo, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Link } from '@tanstack/react-router'
import {
  KeyRound,
  Pencil,
  Play,
  Plus,
  Power,
  RefreshCw,
  Search,
  Server,
  Trash2,
  Wifi,
  Wrench,
} from 'lucide-react'
import { toast } from 'sonner'
import {
  api,
  type CopilotToolSpec,
  type CredentialRow,
  type CredentialUpsert,
  type EnvironmentRow,
  type EnvironmentUpsert,
} from '@/lib/jagent'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from '@/components/ui/card'
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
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
import { Textarea } from '@/components/ui/textarea'
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs'
import { EmptyState } from '@/components/empty-state'
import { ErrorState } from '@/components/error-state'
import { AppHeader } from '@/components/layout/app-header'
import { Main } from '@/components/layout/main'
import { PageHeader } from '@/components/page-header'
import { StatusBadge } from '@/components/status-badge'
import { UsageGuideCard } from '@/components/usage-guide-card'

type FormState = {
  env_id: string
  name: string
  base_url: string
  auth_type: string
  auth_value: string
  credential_id: string
  headers_text: string
  start_command: string
  note: string
}

const EMPTY_FORM: FormState = {
  env_id: '',
  name: '',
  base_url: '',
  auth_type: 'none',
  auth_value: '',
  credential_id: '',
  headers_text: '',
  start_command: '',
  note: '',
}

function isLocalUrl(url: string): boolean {
  try {
    const host = new URL(url).hostname.toLowerCase()
    return host === 'localhost' || host === '127.0.0.1' || host === '::1' || host === '[::1]'
  } catch {
    return false
  }
}

export function Environments() {
  const queryClient = useQueryClient()
  const query = useQuery({
    queryKey: ['environments'],
    queryFn: () => api.listEnvironments(),
  })
  const credentialsQuery = useQuery({
    queryKey: ['credentials'],
    queryFn: () => api.listCredentials(),
  })
  const [open, setOpen] = useState(false)
  const [editing, setEditing] = useState<EnvironmentRow | null>(null)
  const [form, setForm] = useState<FormState>(EMPTY_FORM)
  const [formError, setFormError] = useState<string | null>(null)

  const environments = useMemo(
    () => query.data?.environments ?? [],
    [query.data]
  )
  const enabledCount = useMemo(
    () => environments.filter((row) => row.status === 'active').length,
    [environments]
  )

  const refresh = () => {
    void queryClient.invalidateQueries({ queryKey: ['environments'] })
    void queryClient.invalidateQueries({ queryKey: ['credentials'] })
    void queryClient.invalidateQueries({ queryKey: ['copilot-tools'] })
  }

  const save = useMutation({
    mutationFn: async () => {
      const payload = toPayload(form, Boolean(editing))
      if (editing) {
        await api.updateEnvironment(editing.env_id, payload)
      } else {
        await api.addEnvironment(payload)
      }
    },
    onSuccess: () => {
      toast.success(editing ? '已更新' : '已创建')
      setOpen(false)
      setEditing(null)
      setForm(EMPTY_FORM)
      refresh()
    },
    onError: (error) => setFormError(errorText(error)),
  })

  const activate = useMutation({
    mutationFn: (envId: string) => api.activateEnvironment(envId),
    onSuccess: () => {
      toast.success('已启用；能力矩阵已重建')
      refresh()
    },
    onError: (error) => toast.error(errorText(error)),
  })

  const deactivateOne = useMutation({
    mutationFn: (envId: string) => api.deactivateOneEnvironment(envId),
    onSuccess: () => {
      toast.success('已停用该服务；能力矩阵已重建')
      refresh()
    },
    onError: (error) => toast.error(errorText(error)),
  })

  const ping = useMutation({
    mutationFn: (envId: string) => api.pingEnvironment(envId),
    onSuccess: (res) => {
      if (res.ok) {
        toast.success(
          `连通成功（${res.tools_count} 个工具，${res.latency_ms}ms）`
        )
      } else {
        toast.error(`连接失败：${res.error || '未知错误'}`)
      }
      refresh()
    },
    onError: (error) => toast.error(errorText(error)),
  })

  const startEnv = useMutation({
    mutationFn: (envId: string) => api.startEnvironment(envId),
    onSuccess: (res) => {
      if (res.ok) {
        toast.success(res.detail || `已启动（${res.tools_count} 个工具）`)
      } else {
        toast.info(res.detail || '已拉起进程，请稍后点击测试确认')
      }
      refresh()
    },
    onError: (error) => toast.error(errorText(error)),
  })

  const probeAll = useMutation({
    mutationFn: () => api.probeAllEnvironments(),
    onSuccess: (res) => {
      const startedHint =
        res.started.length > 0 ? `；已自动拉起 ${res.started.join('、')}` : ''
      toast.success(
        `探测完成：${res.online} 个在线，${res.offline} 个未连接${startedHint}`
      )
      refresh()
    },
    onError: (error) => toast.error(errorText(error)),
  })

  const remove = useMutation({
    mutationFn: (envId: string) => api.deleteEnvironment(envId),
    onSuccess: () => {
      toast.success('已删除')
      refresh()
    },
    onError: (error) => toast.error(errorText(error)),
  })

  function openCreate() {
    setEditing(null)
    setForm(EMPTY_FORM)
    setFormError(null)
    setOpen(true)
  }

  function openEdit(row: EnvironmentRow) {
    setEditing(row)
    setForm({
      env_id: row.env_id,
      name: row.name,
      base_url: row.base_url,
      auth_type: row.auth.type || 'none',
      auth_value: '',
      credential_id: row.credential_id || '',
      headers_text: Object.entries(row.headers ?? {})
        .map(([k, v]) => `${k}: ${v}`)
        .join('\n'),
      start_command: row.start_command || '',
      note: row.note,
    })
    setFormError(null)
    setOpen(true)
  }

  return (
    <>
      <AppHeader />
      <Main fluid className='flex flex-1 flex-col gap-6'>
        <PageHeader
          title='工具与 MCP'
          description='管理外部 MCP 工具源连接，并查看 Agent 当前可用的全部内置工具与子代理能力。'
          actions={
            <div className='flex items-center gap-2'>
              <Button
                variant='outline'
                onClick={() => probeAll.mutate()}
                disabled={probeAll.isPending || enabledCount === 0}
                title='尝试启动已配置启动命令的离线本机服务，并探测全部已启用 MCP 服务'
              >
                <RefreshCw
                  className={probeAll.isPending ? 'size-4 animate-spin' : 'size-4'}
                />
                {probeAll.isPending ? '探测中…' : '一键启动 / 探测全部'}
              </Button>
              <Button onClick={openCreate}>
                <Plus className='size-4' />
                新建 MCP 服务
              </Button>
            </div>
          }
        />

        <UsageGuideCard
          title='如何使用工具与凭据'
          steps={[
            '在“MCP 连接”中配置并激活外部工具服务，点击 Ping 可检测连通性。',
            '在“凭据管理”中保存 API 测试或服务所需的 Bearer Token / Header 密钥，供 API 验真安全引用。',
          ]}
          defaultOpen={false}
        />

        <Tabs defaultValue='mcp' className='space-y-4'>
          <TabsList>
            <TabsTrigger value='mcp'>
              <Server className='size-4' />
              MCP 连接
            </TabsTrigger>
            <TabsTrigger value='tools'>
              <Wrench className='size-4' />
              可用工具
            </TabsTrigger>
            <TabsTrigger value='credentials'>
              <KeyRound className='size-4' />
              凭据管理
            </TabsTrigger>
          </TabsList>

          <TabsContent value='mcp' className='space-y-4'>

        {query.error ? (
          <ErrorState
            message={errorText(query.error)}
            onRetry={() => {
              void query.refetch()
            }}
          />
        ) : query.isPending ? (
          <p className='text-sm text-muted-foreground'>读取中…</p>
        ) : environments.length === 0 ? (
          <EmptyState
            title='还没有配置外部工具'
            description='先加一个 MCP 服务；否则 Agent 只能用内置的文件与命令工具。'
            icon={Server}
            action={
              <Button size='sm' onClick={openCreate}>
                新建服务
              </Button>
            }
          />
        ) : (
          <div className='overflow-hidden rounded-xl border'>
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>服务</TableHead>
                  <TableHead>MCP 端点</TableHead>
                  <TableHead>凭据</TableHead>
                  <TableHead>状态</TableHead>
                  <TableHead>备注</TableHead>
                  <TableHead className='w-56 text-right'>操作</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {environments.map((row) => {
                  const isEnabled = row.status === 'active'
                  return (
                    <TableRow key={row.env_id}>
                      <TableCell>
                        <div className='flex flex-col gap-0.5'>
                          <span className='font-medium'>
                            {row.name || row.env_id}
                          </span>
                          <span className='font-mono text-xs text-muted-foreground'>
                            {row.env_id}
                          </span>
                        </div>
                      </TableCell>
                      <TableCell className='max-w-[320px] truncate font-mono text-xs'>
                        {row.base_url}
                      </TableCell>
                      <TableCell className='text-xs text-muted-foreground'>
                        {row.credential_id ? (
                          <Badge variant='outline' className='font-mono text-[11px]'>
                            共享: {row.credential_id}
                          </Badge>
                        ) : (
                          row.auth.type
                        )}
                      </TableCell>
                      <TableCell>
                        <div className='flex flex-col gap-1'>
                          <div className='flex items-center gap-1.5'>
                            <StatusBadge status={row.status} />
                            {row.bridge_status ? (
                              <Badge
                                variant={
                                  row.bridge_status === 'online'
                                    ? 'secondary'
                                    : 'outline'
                                }
                                className='text-[10px]'
                              >
                                {row.bridge_status === 'online'
                                  ? `已连接 · ${row.tools_count ?? 0} 工具`
                                  : '未连接'}
                              </Badge>
                            ) : null}
                          </div>
                          {row.status_detail &&
                          row.bridge_status === 'offline' ? (
                            <span className='text-[11px] text-amber-600 dark:text-amber-400'>
                              {row.status_detail}
                            </span>
                          ) : null}
                        </div>
                      </TableCell>
                      <TableCell className='max-w-[220px] truncate text-sm text-muted-foreground'>
                        {row.note || '—'}
                      </TableCell>
                      <TableCell>
                        <div className='flex justify-end gap-1 whitespace-nowrap'>
                          {isEnabled && row.bridge_status === 'offline' ? (
                            row.start_command ? (
                              <Button
                                variant='outline'
                                size='sm'
                                onClick={() => startEnv.mutate(row.env_id)}
                                disabled={startEnv.isPending}
                                title='一键启动本机桥接服务'
                              >
                                <Play className='size-3.5' />
                                一键启动
                              </Button>
                            ) : isLocalUrl(row.base_url) ? (
                              <Button
                                variant='outline'
                                size='sm'
                                onClick={() => openEdit(row)}
                                title='配置本地启动命令以便一键启动'
                              >
                                <Play className='size-3.5' />
                                配置并启动
                              </Button>
                            ) : null
                          ) : null}
                          {isEnabled &&
                          row.bridge_status === 'offline' &&
                          !row.start_command &&
                          !isLocalUrl(row.base_url) ? (
                            <Button
                              variant='outline'
                              size='sm'
                              onClick={() => ping.mutate(row.env_id)}
                              disabled={ping.isPending}
                              title='重新探测远程 MCP 端点连通性'
                            >
                              <RefreshCw className='size-3.5' />
                              重新探测
                            </Button>
                          ) : (
                            <Button
                              variant='ghost'
                              size='sm'
                              onClick={() => ping.mutate(row.env_id)}
                              disabled={ping.isPending}
                              title='测试 MCP 端点连通性'
                            >
                              <Wifi className='size-4' />
                              测试
                            </Button>
                          )}
                          {isEnabled ? (
                            <Button
                              variant='ghost'
                              size='sm'
                              onClick={() => deactivateOne.mutate(row.env_id)}
                              disabled={deactivateOne.isPending}
                            >
                              <Power className='size-4' />
                              停用
                            </Button>
                          ) : (
                            <Button
                              variant='ghost'
                              size='sm'
                              onClick={() => activate.mutate(row.env_id)}
                              disabled={activate.isPending}
                            >
                              <Power className='size-4' />
                              启用
                            </Button>
                          )}
                          <Button
                            variant='ghost'
                            size='icon'
                            onClick={() => openEdit(row)}
                            title='编辑服务配置'
                          >
                            <Pencil className='size-4' />
                          </Button>
                          <Button
                            variant='ghost'
                            size='icon'
                            className='text-destructive'
                            onClick={() => {
                              if (
                                window.confirm(
                                  `删除环境 ${row.env_id}？软删，历史保留。`
                                )
                              ) {
                                remove.mutate(row.env_id)
                              }
                            }}
                          >
                            <Trash2 className='size-4' />
                          </Button>
                        </div>
                      </TableCell>
                    </TableRow>
                  )
                })}
              </TableBody>
            </Table>
          </div>
        )}

        {enabledCount > 0 ? (
          <p className='text-xs text-muted-foreground'>
            当前已启用{' '}
            <span className='font-medium text-foreground'>{enabledCount}</span>{' '}
            个 MCP 服务 ·{' '}
            <Link to='/' className='underline underline-offset-4'>
              去工作台使用
            </Link>
          </p>
        ) : null}
          </TabsContent>

          <TabsContent value='tools'>
            <AvailableToolsPanel />
          </TabsContent>

          <TabsContent value='credentials'>
            <CredentialsPanel />
          </TabsContent>
        </Tabs>
      </Main>

      <Dialog open={open} onOpenChange={setOpen}>
        <DialogContent className='max-h-[90vh] overflow-y-auto sm:max-w-xl'>
          <DialogHeader>
            <DialogTitle>
              {editing ? '编辑 MCP 服务' : '新建 MCP 服务'}
            </DialogTitle>
            <DialogDescription>
              凭据只存在本地数据根，接口永远返回掩码。留空则沿用 `.env` 里的共享
              key。
            </DialogDescription>
          </DialogHeader>

          <div className='grid gap-4 py-2'>
            <div className='grid grid-cols-2 gap-3'>
              <Field
                label='服务 ID'
                hint='能力矩阵里作为工具前缀，例如 meta / a_share'
              >
                <Input
                  value={form.env_id}
                  disabled={Boolean(editing)}
                  placeholder='a_share'
                  onChange={(event) =>
                    setForm({ ...form, env_id: event.target.value })
                  }
                />
              </Field>
              <Field label='显示名'>
                <Input
                  value={form.name}
                  placeholder='同花顺行情'
                  onChange={(event) =>
                    setForm({ ...form, name: event.target.value })
                  }
                />
              </Field>
            </div>

            <Field label='MCP 端点' hint='JSON-RPC over HTTP 的服务地址'>
              <Input
                value={form.base_url}
                placeholder='https://example.com/mcp/a-share'
                onChange={(event) =>
                  setForm({ ...form, base_url: event.target.value })
                }
              />
            </Field>

            <Field
              label='引用共享凭据（可选）'
              hint='选用「凭据管理」中的共享凭据，多个 MCP 服务可共用同一份密钥'
            >
              <Select
                value={form.credential_id || '__none__'}
                onValueChange={(value) =>
                  setForm({
                    ...form,
                    credential_id: value === '__none__' ? '' : value,
                  })
                }
              >
                <SelectTrigger>
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  <SelectItem value='__none__'>
                    不使用共享凭据（独立配置）
                  </SelectItem>
                  {(credentialsQuery.data?.credentials ?? []).map((cred) => (
                    <SelectItem key={cred.cred_id} value={cred.cred_id}>
                      {cred.name} ({cred.cred_id} · {cred.scheme})
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </Field>

            <div className='grid grid-cols-2 gap-3'>
              <Field
                label='凭据类型'
                hint='bearer 发 Authorization；api_key 发 X-api-key'
              >
                <Select
                  value={form.auth_type}
                  disabled={Boolean(form.credential_id)}
                  onValueChange={(value) =>
                    setForm({ ...form, auth_type: value })
                  }
                >
                  <SelectTrigger>
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value='none'>none（无凭据）</SelectItem>
                    <SelectItem value='bearer'>bearer（Bearer Token）</SelectItem>
                    <SelectItem value='api_key'>api_key（X-api-key）</SelectItem>
                  </SelectContent>
                </Select>
              </Field>
              <Field label='凭据'>
                <Input
                  type='password'
                  value={form.auth_value}
                  disabled={
                    Boolean(form.credential_id) || form.auth_type === 'none'
                  }
                  placeholder={
                    form.credential_id
                      ? `已绑定共享凭据 ${form.credential_id}`
                      : editing
                        ? '留空则保留原凭据'
                        : '服务端 token / key；留空用共享 key'
                  }
                  onChange={(event) =>
                    setForm({ ...form, auth_value: event.target.value })
                  }
                />
              </Field>
            </div>

            <Field
              label='自定义请求头（可选）'
              hint='每行一条 Key: Value，例如 X-Apifox-Api-Version: 2025-09-01'
            >
              <Textarea
                rows={2}
                value={form.headers_text}
                placeholder='X-Apifox-Api-Version: 2025-09-01'
                className='font-mono text-xs'
                onChange={(event) =>
                  setForm({ ...form, headers_text: event.target.value })
                }
              />
            </Field>

            <Field label='本地启动命令（可选，支持一键拉起本机桥接服务）'>
              <Input
                value={form.start_command}
                placeholder='例如：ego-browser mcp'
                className='font-mono text-xs'
                onChange={(event) =>
                  setForm({ ...form, start_command: event.target.value })
                }
              />
            </Field>

            <Field label='备注'>
              <Textarea
                rows={2}
                value={form.note}
                onChange={(event) =>
                  setForm({ ...form, note: event.target.value })
                }
              />
            </Field>

            {formError ? (
              <p className='text-sm text-destructive'>{formError}</p>
            ) : null}
          </div>

          <DialogFooter>
            <Button variant='outline' onClick={() => setOpen(false)}>
              取消
            </Button>
            <Button
              onClick={() => {
                setFormError(null)
                save.mutate()
              }}
              disabled={save.isPending}
            >
              {save.isPending ? '保存中…' : '保存'}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </>
  )
}

function Field({
  label,
  hint,
  children,
}: {
  label: string
  hint?: string
  children: React.ReactNode
}) {
  return (
    <div className='space-y-1.5'>
      <Label className='text-xs'>{label}</Label>
      {children}
      {hint ? <p className='text-xs text-muted-foreground'>{hint}</p> : null}
    </div>
  )
}

function parseHeaders(raw: string): Record<string, string> {
  const out: Record<string, string> = {}
  for (const line of raw.split('\n')) {
    const trimmed = line.trim()
    if (!trimmed) continue
    const idx = trimmed.indexOf(':')
    if (idx <= 0) {
      throw new Error(`请求头格式应为 "Key: Value"，当前：${trimmed}`)
    }
    const k = trimmed.slice(0, idx).trim()
    const v = trimmed.slice(idx + 1).trim()
    if (k && v) out[k] = v
  }
  return out
}

function toPayload(form: FormState, isEditing: boolean): EnvironmentUpsert {
  if (
    !form.credential_id &&
    form.auth_type !== 'none' &&
    !isEditing &&
    !form.auth_value.trim()
  ) {
    throw new Error('认证类型不是 none 时必须填写凭据。')
  }
  return {
    env_id: form.env_id.trim(),
    name: form.name.trim(),
    base_url: form.base_url.trim(),
    auth: {
      type: form.credential_id ? 'none' : form.auth_type,
      value: form.credential_id ? '' : form.auth_value,
    },
    credential_id: form.credential_id,
    headers: parseHeaders(form.headers_text),
    start_command: form.start_command.trim(),
    note: form.note,
  }
}

function errorText(error: unknown): string {
  if (error instanceof Error) return error.message
  return '操作失败，请重试。'
}

type ToolGroupKey = (
  | 'ops'
  | 'api_studio'
  | 'filesystem'
  | 'mcp'
  | 'platform'
  | 'context'
)

const GROUP_LABELS: Record<ToolGroupKey, { title: string; desc: string }> = {
  ops: {
    title: '运维中心能力',
    desc: '服务巡检、契约漂移检测、Runbook 审批执行与故障调查自愈',
  },
  api_studio: {
    title: 'API 验真能力',
    desc: 'OpenAPI 导入、合规审计、4 维用例生成、链路测试与失败诊断',
  },
  filesystem: {
    title: '本地文件能力',
    desc: '受控工作区目录浏览、文件读取与安全写入',
  },
  mcp: {
    title: 'MCP 外部工具',
    desc: '从已激活的 MCP 服务动态发现与调用的外部工具',
  },
  platform: {
    title: '平台与模型能力',
    desc: 'BYO-LLM 模型查看与平台运行状态检查',
  },
  context: {
    title: '上下文管理能力',
    desc: '查看会话上下文分段构成与执行历史消息压缩',
  },
}

function classifyTool(category: string): ToolGroupKey {
  if (category === 'ops') return 'ops'
  if (category === 'api_studio') return 'api_studio'
  if (category === 'filesystem') return 'filesystem'
  if (category === 'mcp') return 'mcp'
  if (category === 'context') return 'context'
  return 'platform'
}

function AvailableToolsPanel() {
  const [keyword, setKeyword] = useState('')
  const query = useQuery({
    queryKey: ['copilot-tools'],
    queryFn: () => api.copilotTools(),
    retry: false,
  })

  const grouped = useMemo(() => {
    const q = keyword.trim().toLowerCase()
    const items = (query.data?.tools ?? []).filter(
      (t) =>
        !q ||
        t.name.toLowerCase().includes(q) ||
        t.description.toLowerCase().includes(q)
    )
    const groups: Record<ToolGroupKey, CopilotToolSpec[]> = {
      ops: [],
      api_studio: [],
      filesystem: [],
      mcp: [],
      platform: [],
      context: [],
    }
    for (const tool of items) {
      groups[classifyTool(tool.category)].push(tool)
    }
    return groups
  }, [query.data, keyword])

  if (query.error) {
    return (
      <ErrorState
        message={errorText(query.error)}
        onRetry={() => {
          void query.refetch()
        }}
      />
    )
  }

  if (query.isPending) {
    return <p className='text-sm text-muted-foreground'>读取可用工具中…</p>
  }

  const total = query.data?.tools.length ?? 0

  return (
    <div className='space-y-4'>
      <div className='flex flex-wrap items-center justify-between gap-3'>
        <div className='relative w-full max-w-sm'>
          <Search className='absolute top-2.5 left-2.5 size-4 text-muted-foreground' />
          <Input
            value={keyword}
            onChange={(event) => setKeyword(event.target.value)}
            placeholder='搜索工具名称或用途…'
            className='pl-8'
          />
        </div>
        <span className='text-xs text-muted-foreground'>
          共 {total} 个已注册业务工具
        </span>
      </div>

      {(
        ['ops', 'api_studio', 'filesystem', 'mcp', 'platform', 'context'] as const
      ).map(
        (groupKey) => {
          const list = grouped[groupKey]
          if (list.length === 0) return null
          const meta = GROUP_LABELS[groupKey]
          return (
            <Card key={groupKey}>
              <CardHeader className='pb-3'>
                <div className='flex items-center justify-between'>
                  <div>
                    <CardTitle className='text-base'>{meta.title}</CardTitle>
                    <CardDescription>{meta.desc}</CardDescription>
                  </div>
                  <Badge variant='secondary'>{list.length}</Badge>
                </div>
              </CardHeader>
              <CardContent className='grid gap-3 md:grid-cols-2 lg:grid-cols-3'>
                {list.map((tool) => (
                  <div
                    key={tool.name}
                    className='flex flex-col justify-between gap-2 rounded-lg border p-3'
                  >
                    <div className='space-y-1.5'>
                      <div className='flex items-center justify-between gap-2'>
                        <span className='truncate font-mono text-xs font-semibold'>
                          {tool.name}
                        </span>
                        <div className='flex shrink-0 items-center gap-1'>
                          <Badge
                            variant={tool.is_write ? 'outline' : 'secondary'}
                            className='text-[10px]'
                          >
                            {tool.is_write ? '需审批' : '只读'}
                          </Badge>
                          <Badge variant='outline' className='text-[10px]'>
                            {Object.keys(tool.parameters ?? {}).length} 参数
                          </Badge>
                        </div>
                      </div>
                      <p className='line-clamp-3 text-xs text-muted-foreground'>
                        {tool.description || '无说明'}
                      </p>
                    </div>
                  </div>
                ))}
              </CardContent>
            </Card>
          )
        }
      )}
    </div>
  )
}


type CredFormState = {
  cred_id: string
  name: string
  scheme: string
  source: 'secret' | 'env'
  secret: string
  env_ref: string
  header_name: string
  param_name: string
  username: string
  note: string
}

const EMPTY_CRED_FORM: CredFormState = {
  cred_id: '',
  name: '',
  scheme: 'bearer',
  source: 'secret',
  secret: '',
  env_ref: '',
  header_name: 'X-api-key',
  param_name: 'key',
  username: '',
  note: '',
}

function CredentialsPanel() {
  const queryClient = useQueryClient()
  const query = useQuery({
    queryKey: ['credentials'],
    queryFn: () => api.listCredentials(),
  })
  const [open, setOpen] = useState(false)
  const [editing, setEditing] = useState<CredentialRow | null>(null)
  const [form, setForm] = useState<CredFormState>(EMPTY_CRED_FORM)
  const [formError, setFormError] = useState<string | null>(null)

  const refresh = () => {
    void queryClient.invalidateQueries({ queryKey: ['credentials'] })
    void queryClient.invalidateQueries({ queryKey: ['environments'] })
    void queryClient.invalidateQueries({ queryKey: ['capabilities'] })
    void queryClient.invalidateQueries({ queryKey: ['planner-capabilities'] })
  }

  const save = useMutation({
    mutationFn: async () => {
      const credId = form.cred_id.trim()
      if (!credId) throw new Error('凭据 ID 不能为空')
      const payload: CredentialUpsert = {
        cred_id: credId,
        name: form.name.trim() || credId,
        scheme: form.scheme,
        secret: form.source === 'secret' ? form.secret : '',
        env_ref: form.source === 'env' ? form.env_ref.trim() : '',
        header_name: form.scheme === 'header' ? form.header_name.trim() : '',
        param_name: form.scheme === 'query' ? form.param_name.trim() : '',
        username: form.scheme === 'basic' ? form.username.trim() : '',
        note: form.note,
      }
      if (editing) {
        await api.updateCredential(editing.cred_id, payload)
      } else {
        await api.addCredential(payload)
      }
    },
    onSuccess: () => {
      toast.success(editing ? '凭据已更新并热重载' : '凭据已创建')
      setOpen(false)
      setEditing(null)
      setForm(EMPTY_CRED_FORM)
      refresh()
    },
    onError: (error) => setFormError(errorText(error)),
  })

  const remove = useMutation({
    mutationFn: (credId: string) => api.deleteCredential(credId),
    onSuccess: () => {
      toast.success('凭据已删除')
      refresh()
    },
    onError: (error) => toast.error(errorText(error)),
  })

  function openCreate() {
    setEditing(null)
    setForm(EMPTY_CRED_FORM)
    setFormError(null)
    setOpen(true)
  }

  function openEdit(row: CredentialRow) {
    setEditing(row)
    setForm({
      cred_id: row.cred_id,
      name: row.name,
      scheme: row.scheme || 'bearer',
      source: row.env_ref ? 'env' : 'secret',
      secret: '',
      env_ref: row.env_ref || '',
      header_name: row.header_name || 'X-api-key',
      param_name: row.param_name || 'key',
      username: row.username || '',
      note: row.note,
    })
    setFormError(null)
    setOpen(true)
  }

  const credentials = query.data?.credentials ?? []

  return (
    <div className='space-y-4'>
      <div className='flex flex-wrap items-center justify-between gap-2'>
        <p className='text-xs text-muted-foreground'>
          统一管理 API Key / Token，支持 Bearer、自定义 Header、URL Query
          参数与 .env 变量引用。修改凭据后自动热重载关联 MCP 服务。
        </p>
        <Button size='sm' onClick={openCreate}>
          <Plus className='size-4' />
          新建凭据
        </Button>
      </div>

      {query.error ? (
        <ErrorState
          message={errorText(query.error)}
          onRetry={() => {
            void query.refetch()
          }}
        />
      ) : query.isPending ? (
        <p className='text-sm text-muted-foreground'>读取凭据库中…</p>
      ) : credentials.length === 0 ? (
        <EmptyState
          title='暂无共享凭据'
          description='先新建一条凭据，后续多个 MCP 服务可直接下拉复用。'
          icon={KeyRound}
          action={
            <Button size='sm' onClick={openCreate}>
              新建凭据
            </Button>
          }
        />
      ) : (
        <div className='overflow-hidden rounded-xl border'>
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>凭据</TableHead>
                <TableHead>鉴权方案</TableHead>
                <TableHead>来源 / 状态</TableHead>
                <TableHead>被引用服务</TableHead>
                <TableHead>备注</TableHead>
                <TableHead className='w-28 text-right'>操作</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {credentials.map((row) => (
                <TableRow key={row.cred_id}>
                  <TableCell>
                    <div className='flex flex-col gap-0.5'>
                      <span className='font-medium'>{row.name}</span>
                      <span className='font-mono text-xs text-muted-foreground'>
                        {row.cred_id}
                      </span>
                    </div>
                  </TableCell>
                  <TableCell className='font-mono text-xs'>
                    {row.scheme}
                    {row.header_name ? ` (${row.header_name})` : ''}
                    {row.param_name ? ` (?${row.param_name}=)` : ''}
                  </TableCell>
                  <TableCell className='text-xs'>
                    {row.env_ref ? (
                      <Badge variant='outline' className='font-mono text-[11px]'>
                        env:{row.env_ref}
                      </Badge>
                    ) : row.configured ? (
                      <span className='font-mono text-muted-foreground'>
                        {row.secret_mask}
                      </span>
                    ) : (
                      <span className='text-amber-600'>未配置</span>
                    )}
                  </TableCell>
                  <TableCell>
                    {row.used_by.length > 0 ? (
                      <div className='flex flex-wrap gap-1'>
                        {row.used_by.map((svc) => (
                          <Badge
                            key={svc}
                            variant='secondary'
                            className='font-mono text-[10px]'
                          >
                            {svc}
                          </Badge>
                        ))}
                      </div>
                    ) : (
                      <span className='text-xs text-muted-foreground'>—</span>
                    )}
                  </TableCell>
                  <TableCell className='max-w-[200px] truncate text-xs text-muted-foreground'>
                    {row.note || '—'}
                  </TableCell>
                  <TableCell>
                    <div className='flex justify-end gap-1'>
                      <Button
                        variant='ghost'
                        size='icon'
                        onClick={() => openEdit(row)}
                        title='编辑凭据'
                      >
                        <Pencil className='size-4' />
                      </Button>
                      <Button
                        variant='ghost'
                        size='icon'
                        className='text-destructive'
                        onClick={() => {
                          if (
                            window.confirm(
                              `删除凭据 ${row.cred_id}？（若正被 MCP 引用会拒绝删除）`
                            )
                          ) {
                            remove.mutate(row.cred_id)
                          }
                        }}
                      >
                        <Trash2 className='size-4' />
                      </Button>
                    </div>
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </div>
      )}

      <Dialog open={open} onOpenChange={setOpen}>
        <DialogContent className='max-h-[90vh] overflow-y-auto sm:max-w-lg'>
          <DialogHeader>
            <DialogTitle>{editing ? '编辑共享凭据' : '新建共享凭据'}</DialogTitle>
            <DialogDescription>
              凭据只保存在本地数据目录，接口永远返回脱敏掩码。
            </DialogDescription>
          </DialogHeader>

          <div className='space-y-3'>
            <div className='grid grid-cols-2 gap-3'>
              <Field label='凭据 ID'>
                <Input
                  value={form.cred_id}
                  disabled={Boolean(editing)}
                  placeholder='apifox_personal'
                  onChange={(e) =>
                    setForm({ ...form, cred_id: e.target.value })
                  }
                />
              </Field>
              <Field label='显示名'>
                <Input
                  value={form.name}
                  placeholder='Apifox 个人令牌'
                  onChange={(e) => setForm({ ...form, name: e.target.value })}
                />
              </Field>
            </div>

            <div className='grid grid-cols-2 gap-3'>
              <Field label='鉴权方案'>
                <Select
                  value={form.scheme}
                  onValueChange={(value) => setForm({ ...form, scheme: value })}
                >
                  <SelectTrigger>
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value='bearer'>bearer (Authorization)</SelectItem>
                    <SelectItem value='header'>header (自定义头)</SelectItem>
                    <SelectItem value='query'>query (URL 参数)</SelectItem>
                    <SelectItem value='basic'>basic (Basic Auth)</SelectItem>
                  </SelectContent>
                </Select>
              </Field>
              <Field label='密钥来源'>
                <Select
                  value={form.source}
                  onValueChange={(value) =>
                    setForm({
                      ...form,
                      source: value === 'env' ? 'env' : 'secret',
                    })
                  }
                >
                  <SelectTrigger>
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value='secret'>直接填写密钥</SelectItem>
                    <SelectItem value='env'>引用 .env 环境变量</SelectItem>
                  </SelectContent>
                </Select>
              </Field>
            </div>

            {form.scheme === 'header' ? (
              <Field label='Header 名称'>
                <Input
                  value={form.header_name}
                  placeholder='X-api-key'
                  onChange={(e) =>
                    setForm({ ...form, header_name: e.target.value })
                  }
                />
              </Field>
            ) : null}

            {form.scheme === 'query' ? (
              <Field label='Query 参数名'>
                <Input
                  value={form.param_name}
                  placeholder='key'
                  onChange={(e) =>
                    setForm({ ...form, param_name: e.target.value })
                  }
                />
              </Field>
            ) : null}

            {form.scheme === 'basic' ? (
              <Field label='用户名'>
                <Input
                  value={form.username}
                  onChange={(e) =>
                    setForm({ ...form, username: e.target.value })
                  }
                />
              </Field>
            ) : null}

            {form.source === 'env' ? (
              <Field label='环境变量名' hint='例如 JAGENT_MCP_API_KEY'>
                <Input
                  value={form.env_ref}
                  placeholder='JAGENT_MCP_API_KEY'
                  onChange={(e) =>
                    setForm({ ...form, env_ref: e.target.value })
                  }
                />
              </Field>
            ) : (
              <Field label='密钥'>
                <Input
                  type='password'
                  value={form.secret}
                  placeholder={editing ? '留空则保留原密钥' : '输入 API Key / Token'}
                  onChange={(e) => setForm({ ...form, secret: e.target.value })}
                />
              </Field>
            )}

            <Field label='备注'>
              <Textarea
                rows={2}
                value={form.note}
                onChange={(e) => setForm({ ...form, note: e.target.value })}
              />
            </Field>

            {formError ? (
              <p className='text-sm text-destructive'>{formError}</p>
            ) : null}
          </div>

          <DialogFooter>
            <Button variant='outline' onClick={() => setOpen(false)}>
              取消
            </Button>
            <Button
              onClick={() => {
                setFormError(null)
                save.mutate()
              }}
              disabled={save.isPending}
            >
              {save.isPending ? '保存中…' : '保存'}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  )
}
