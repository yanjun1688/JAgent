import { useMemo, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Link } from '@tanstack/react-router'
import { Pencil, Plus, Power, Search, Server, Trash2, Wifi, Wrench } from 'lucide-react'
import { toast } from 'sonner'
import {
  api,
  type EnvironmentRow,
  type EnvironmentUpsert,
  type PlannerCapability,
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

type FormState = {
  env_id: string
  name: string
  base_url: string
  auth_type: string
  auth_value: string
  headers_text: string
  note: string
}

const EMPTY_FORM: FormState = {
  env_id: '',
  name: '',
  base_url: '',
  auth_type: 'none',
  auth_value: '',
  headers_text: '',
  note: '',
}

export function Environments() {
  const queryClient = useQueryClient()
  const query = useQuery({
    queryKey: ['environments'],
    queryFn: () => api.listEnvironments(),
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
    void queryClient.invalidateQueries({ queryKey: ['capabilities'] })
    void queryClient.invalidateQueries({ queryKey: ['planner-capabilities'] })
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
      headers_text: Object.entries(row.headers ?? {})
        .map(([k, v]) => `${k}: ${v}`)
        .join('\n'),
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
            <Button onClick={openCreate}>
              <Plus className='size-4' />
              新建 MCP 服务
            </Button>
          }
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
                  <TableHead className='w-40 text-right'>操作</TableHead>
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
                        {row.auth.type}
                      </TableCell>
                      <TableCell>
                        <StatusBadge status={row.status} />
                      </TableCell>
                      <TableCell className='max-w-[220px] truncate text-sm text-muted-foreground'>
                        {row.note || '—'}
                      </TableCell>
                      <TableCell>
                        <div className='flex justify-end gap-1'>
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

            <div className='grid grid-cols-2 gap-3'>
              <Field
                label='凭据类型'
                hint='bearer 发 Authorization；api_key 发 X-api-key'
              >
                <Select
                  value={form.auth_type}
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
                  disabled={form.auth_type === 'none'}
                  placeholder={
                    editing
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
  if (form.auth_type !== 'none' && !isEditing && !form.auth_value.trim()) {
    throw new Error('认证类型不是 none 时必须填写凭据。')
  }
  return {
    env_id: form.env_id.trim(),
    name: form.name.trim(),
    base_url: form.base_url.trim(),
    auth: { type: form.auth_type, value: form.auth_value },
    headers: parseHeaders(form.headers_text),
    note: form.note,
  }
}

function errorText(error: unknown): string {
  if (error instanceof Error) return error.message
  return '操作失败，请重试。'
}

type ToolGroupKey = 'local' | 'subagent' | 'mcp'

const GROUP_LABELS: Record<ToolGroupKey, { title: string; desc: string }> = {
  subagent: {
    title: '子代理能力',
    desc: '支持自主多步探索或沙箱写-跑-修的高阶能力',
  },
  local: {
    title: '内置本地工具',
    desc: '工作区文件读写、目录列表与命令执行',
  },
  mcp: {
    title: 'MCP 外部工具',
    desc: '通过已启用 MCP 服务发现的外部能力',
  },
}

function classifyTool(name: string): ToolGroupKey {
  if (name === 'code_runner' || name === 'explore') return 'subagent'
  if (name.startsWith('fs_') || name.startsWith('shell_')) return 'local'
  return 'mcp'
}

function paramCount(cap: PlannerCapability): number {
  const props = cap.input_schema?.properties
  if (!props || typeof props !== 'object') return 0
  return Object.keys(props as Record<string, unknown>).length
}

function AvailableToolsPanel() {
  const [keyword, setKeyword] = useState('')
  const query = useQuery({
    queryKey: ['planner-capabilities'],
    queryFn: () => api.plannerCapabilities(),
    retry: false,
  })

  const grouped = useMemo(() => {
    const q = keyword.trim().toLowerCase()
    const items = (query.data?.capabilities ?? []).filter(
      (cap) =>
        !q ||
        cap.name.toLowerCase().includes(q) ||
        cap.when_to_use.toLowerCase().includes(q)
    )
    const groups: Record<ToolGroupKey, PlannerCapability[]> = {
      subagent: [],
      local: [],
      mcp: [],
    }
    for (const cap of items) {
      groups[classifyTool(cap.name)].push(cap)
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

  const total = query.data?.count ?? 0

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
          共 {total} 个已注册能力
        </span>
      </div>

      {(['subagent', 'local', 'mcp'] as const).map((groupKey) => {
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
              {list.map((cap) => (
                <div
                  key={cap.name}
                  className='flex flex-col justify-between gap-2 rounded-lg border p-3'
                >
                  <div className='space-y-1'>
                    <div className='flex items-center justify-between gap-2'>
                      <span className='truncate font-mono text-xs font-semibold'>
                        {cap.name}
                      </span>
                      <Badge variant='outline' className='shrink-0 text-[10px]'>
                        {paramCount(cap)} 参数
                      </Badge>
                    </div>
                    <p className='line-clamp-3 text-xs text-muted-foreground'>
                      {cap.when_to_use || '无说明'}
                    </p>
                  </div>
                </div>
              ))}
            </CardContent>
          </Card>
        )
      })}
    </div>
  )
}
