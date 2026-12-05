import { useMemo, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Link } from '@tanstack/react-router'
import { Pencil, Plus, Power, Server, Trash2 } from 'lucide-react'
import { toast } from 'sonner'
import { api, type EnvironmentRow, type EnvironmentUpsert } from '@/lib/jagent'
import { AppHeader } from '@/components/layout/app-header'
import { Main } from '@/components/layout/main'
import { PageHeader } from '@/components/page-header'
import { StatusBadge } from '@/components/status-badge'
import { EmptyState } from '@/components/empty-state'
import { ErrorState } from '@/components/error-state'
import { Button } from '@/components/ui/button'
import { Badge } from '@/components/ui/badge'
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

type FormState = {
  env_id: string
  name: string
  base_url: string
  auth_type: string
  auth_value: string
  headers: string
  tls_allow_self_signed: boolean
  note: string
}

const EMPTY_FORM: FormState = {
  env_id: '',
  name: '',
  base_url: '',
  auth_type: 'none',
  auth_value: '',
  headers: '',
  tls_allow_self_signed: false,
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

  const environments = query.data?.environments ?? []
  const activeId = query.data?.active ?? null

  const refresh = () => queryClient.invalidateQueries({ queryKey: ['environments'] })

  const save = useMutation({
    mutationFn: async () => {
      const payload = toPayload(form)
      if (editing) {
        await api.updateEnvironment(editing.env_id, payload)
      } else {
        await api.addEnvironment(payload)
      }
    },
    onSuccess: () => {
      toast.success(editing ? '环境已更新' : '环境已创建')
      setOpen(false)
      setEditing(null)
      setForm(EMPTY_FORM)
      void refresh()
    },
    onError: (error) => setFormError(errorText(error)),
  })

  const activate = useMutation({
    mutationFn: (envId: string) => api.activateEnvironment(envId),
    onSuccess: () => {
      toast.success('已激活；下一轮对话生效')
      void refresh()
    },
    onError: (error) => toast.error(errorText(error)),
  })

  const deactivate = useMutation({
    mutationFn: () => api.deactivateEnvironment(),
    onSuccess: () => {
      toast.success('已停用当前环境')
      void refresh()
    },
    onError: (error) => toast.error(errorText(error)),
  })

  const remove = useMutation({
    mutationFn: (envId: string) => api.deleteEnvironment(envId),
    onSuccess: () => {
      toast.success('环境已删除（软删）')
      void refresh()
    },
    onError: (error) => toast.error(errorText(error)),
  })

  const active = useMemo(
    () => environments.find((row) => row.env_id === activeId),
    [environments, activeId],
  )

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
      headers: Object.keys(row.headers ?? {}).length
        ? JSON.stringify(row.headers, null, 2)
        : '',
      tls_allow_self_signed: row.tls_allow_self_signed,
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
          title='被测环境'
          description='接口目标、凭据与 TLS 设置。激活后对下一轮对话生效；凭据只显示掩码。'
          actions={
            <Button onClick={openCreate}>
              <Plus className='size-4' />
              新建环境
            </Button>
          }
        />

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
            title='还没有被测环境'
            description='先绑定一个目标地址；新建任务时才有可执行的对象。'
            icon={Server}
            action={
              <Button size='sm' onClick={openCreate}>
                新建环境
              </Button>
            }
          />
        ) : (
          <div className='overflow-hidden rounded-xl border'>
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>环境</TableHead>
                  <TableHead>目标地址</TableHead>
                  <TableHead>认证</TableHead>
                  <TableHead>状态</TableHead>
                  <TableHead>备注</TableHead>
                  <TableHead className='w-40 text-right'>操作</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {environments.map((row) => {
                  const isActive = row.env_id === activeId
                  return (
                    <TableRow key={row.env_id}>
                      <TableCell>
                        <div className='flex flex-col gap-0.5'>
                          <span className='font-medium'>{row.name || row.env_id}</span>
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
                        <div className='flex items-center gap-2'>
                          <StatusBadge status={row.status} />
                          {isActive ? <Badge variant='secondary'>当前</Badge> : null}
                        </div>
                      </TableCell>
                      <TableCell className='max-w-[220px] truncate text-sm text-muted-foreground'>
                        {row.note || '—'}
                      </TableCell>
                      <TableCell>
                        <div className='flex justify-end gap-1'>
                          {isActive ? (
                            <Button
                              variant='ghost'
                              size='sm'
                              onClick={() => deactivate.mutate()}
                              disabled={deactivate.isPending}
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
                              激活
                            </Button>
                          )}
                          <Button variant='ghost' size='icon' onClick={() => openEdit(row)}>
                            <Pencil className='size-4' />
                          </Button>
                          <Button
                            variant='ghost'
                            size='icon'
                            className='text-destructive'
                            onClick={() => {
                              if (window.confirm(`删除环境 ${row.env_id}？软删，历史保留。`)) {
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

        {active ? (
          <p className='text-xs text-muted-foreground'>
            当前环境：<span className='font-medium text-foreground'>{active.name || active.env_id}</span>
            {' · '}
            <Link to='/tasks/create' className='underline underline-offset-4'>
              去新建任务
            </Link>
          </p>
        ) : null}
      </Main>

      <Dialog open={open} onOpenChange={setOpen}>
        <DialogContent className='max-h-[90vh] overflow-y-auto sm:max-w-xl'>
          <DialogHeader>
            <DialogTitle>{editing ? '编辑环境' : '新建环境'}</DialogTitle>
            <DialogDescription>
              凭据只存在本地数据根；接口返回永远是掩码。编辑时需重新填写凭据。
            </DialogDescription>
          </DialogHeader>

          <div className='grid gap-4 py-2'>
            <div className='grid grid-cols-2 gap-3'>
              <Field label='环境 ID' hint='小写字母/数字/下划线/连字符'>
                <Input
                  value={form.env_id}
                  disabled={Boolean(editing)}
                  placeholder='staging'
                  onChange={(event) => setForm({ ...form, env_id: event.target.value })}
                />
              </Field>
              <Field label='显示名'>
                <Input
                  value={form.name}
                  placeholder='预发环境'
                  onChange={(event) => setForm({ ...form, name: event.target.value })}
                />
              </Field>
            </div>

            <Field label='Base URL'>
              <Input
                value={form.base_url}
                placeholder='https://api.example.com'
                onChange={(event) => setForm({ ...form, base_url: event.target.value })}
              />
            </Field>

            <div className='grid grid-cols-2 gap-3'>
              <Field label='认证类型'>
                <Select
                  value={form.auth_type}
                  onValueChange={(value) => setForm({ ...form, auth_type: value })}
                >
                  <SelectTrigger>
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value='none'>none</SelectItem>
                    <SelectItem value='bearer'>bearer</SelectItem>
                    <SelectItem value='basic'>basic</SelectItem>
                    <SelectItem value='cookie'>cookie</SelectItem>
                  </SelectContent>
                </Select>
              </Field>
              <Field label='凭据值'>
                <Input
                  type='password'
                  value={form.auth_value}
                  disabled={form.auth_type === 'none'}
                  placeholder={editing ? '重新填写（不回显）' : 'token / base64(user:pass)'}
                  onChange={(event) => setForm({ ...form, auth_value: event.target.value })}
                />
              </Field>
            </div>

            <Field label='Headers' hint='JSON；无则留空'>
              <Textarea
                rows={3}
                value={form.headers}
                placeholder='{"X-Tenant": "demo"}'
                onChange={(event) => setForm({ ...form, headers: event.target.value })}
              />
            </Field>

            <label className='flex items-center gap-2 text-sm'>
              <input
                type='checkbox'
                checked={form.tls_allow_self_signed}
                onChange={(event) =>
                  setForm({ ...form, tls_allow_self_signed: event.target.checked })
                }
              />
              允许自签名 TLS
            </label>

            <Field label='备注'>
              <Textarea
                rows={2}
                value={form.note}
                onChange={(event) => setForm({ ...form, note: event.target.value })}
              />
            </Field>

            {formError ? <p className='text-sm text-destructive'>{formError}</p> : null}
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

function toPayload(form: FormState): EnvironmentUpsert {
  let headers: Record<string, string> = {}
  if (form.headers.trim()) {
    const parsed = JSON.parse(form.headers) as unknown
    if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) {
      throw new Error('Headers 必须是 JSON 对象。')
    }
    headers = Object.fromEntries(
      Object.entries(parsed as Record<string, unknown>).map(([key, value]) => [
        key,
        String(value),
      ]),
    )
  }
  if (form.auth_type !== 'none' && !form.auth_value.trim()) {
    throw new Error('认证类型不是 none 时必须填写凭据；编辑时也要重新填写。')
  }
  return {
    env_id: form.env_id.trim(),
    name: form.name.trim(),
    base_url: form.base_url.trim(),
    auth: { type: form.auth_type, value: form.auth_value },
    headers,
    tls_allow_self_signed: form.tls_allow_self_signed,
    note: form.note,
  }
}

function errorText(error: unknown): string {
  if (error instanceof Error) return error.message
  return '操作失败，请重试。'
}
