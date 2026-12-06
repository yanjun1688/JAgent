import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Pencil, Plus, Target, Trash2, Wand2 } from 'lucide-react'
import { toast } from 'sonner'
import {
  api,
  type EnvironmentRow,
  type StandardRow,
  type StandardUpsert,
} from '@/lib/jagent'
import { AppHeader } from '@/components/layout/app-header'
import { Main } from '@/components/layout/main'
import { PageHeader } from '@/components/page-header'
import { StatusBadge } from '@/components/status-badge'
import { EmptyState } from '@/components/empty-state'
import { ErrorState } from '@/components/error-state'
import { Button } from '@/components/ui/button'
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
import { GenerateStandards } from './generate'

type FormState = {
  standard_id: string
  env_id: string
  scene: string
  business: string
  predicate: string
  //: 绑定方式：优先按接口（跨运行复用）；按步骤是旧格式。
  binding: 'operation' | 'step'
  operation: string
  step_id: string
  field: string
  expected: string
  source_run_id: string
  path: string
  note: string
  status: string
}

const EMPTY_FORM: FormState = {
  standard_id: '',
  env_id: '',
  scene: '',
  business: '',
  predicate: 'status_eq',
  binding: 'operation',
  operation: '',
  step_id: '',
  field: '',
  expected: '200',
  source_run_id: '',
  path: '',
  note: '',
  status: 'active',
}

export function Standards() {
  const queryClient = useQueryClient()
  const standards = useQuery({
    queryKey: ['standards'],
    queryFn: () => api.listStandards(),
  })
  const environments = useQuery({
    queryKey: ['environments'],
    queryFn: () => api.listEnvironments(),
    staleTime: 30_000,
  })

  const [open, setOpen] = useState(false)
  const [generateOpen, setGenerateOpen] = useState(false)
  const [editing, setEditing] = useState<StandardRow | null>(null)
  const [form, setForm] = useState<FormState>(EMPTY_FORM)
  const [formError, setFormError] = useState<string | null>(null)

  const rows = standards.data?.standards ?? []
  const envs = environments.data?.environments ?? []

  const save = useMutation({
    mutationFn: async () => {
      const payload = toPayload(form)
      if (editing) {
        await api.updateStandard(editing.standard_id, payload)
      } else {
        await api.addStandard(payload)
      }
    },
    onSuccess: () => {
      toast.success(editing ? '标准已更新' : '标准已创建')
      setOpen(false)
      setEditing(null)
      setForm(EMPTY_FORM)
      void queryClient.invalidateQueries({ queryKey: ['standards'] })
    },
    onError: (error) => setFormError(errorText(error)),
  })

  const remove = useMutation({
    mutationFn: (id: string) => api.deleteStandard(id),
    onSuccess: () => {
      toast.success('标准已删除（软删）')
      void queryClient.invalidateQueries({ queryKey: ['standards'] })
    },
    onError: (error) => toast.error(errorText(error)),
  })

  function openCreate() {
    setEditing(null)
    setForm({
      ...EMPTY_FORM,
      env_id: environments.data?.active ?? envs[0]?.env_id ?? '',
    })
    setFormError(null)
    setOpen(true)
  }

  function openEdit(row: StandardRow) {
    setEditing(row)
    setForm({
      standard_id: row.standard_id,
      env_id: row.env_id,
      scene: row.scene,
      business: row.business,
      predicate: row.assertion.predicate,
      binding: row.assertion.operation ? 'operation' : 'step',
      operation: row.assertion.operation ?? '',
      step_id: row.assertion.step_id,
      field: row.assertion.field,
      expected:
        row.assertion.predicate === 'observation_present'
          ? ''
          : JSON.stringify(row.assertion.expected ?? ''),
      source_run_id: row.source_run_id,
      path: row.path ?? '',
      note: row.note,
      status: row.status === 'ok' ? 'active' : row.status,
    })
    setFormError(null)
    setOpen(true)
  }

  return (
    <>
      <AppHeader />
      <Main fluid className='flex flex-1 flex-col gap-6'>
        <PageHeader
          title='判定标准'
          description='你确认过的期望。不用会写断言——可以从接口文档生成候选，勾选即可。命中是评估事实，不是验证事实。'
          actions={
            <div className='flex gap-2'>
              <Button variant='outline' onClick={() => setGenerateOpen(true)}>
                <Wand2 className='size-4' />
                从接口文档生成
              </Button>
              <Button onClick={openCreate}>
                <Plus className='size-4' />
                手动新建
              </Button>
            </div>
          }
        />

        {standards.error ? (
          <ErrorState
            message={errorText(standards.error)}
            onRetry={() => {
              void standards.refetch()
            }}
          />
        ) : standards.isPending ? (
          <p className='text-sm text-muted-foreground'>读取中…</p>
        ) : rows.length === 0 ? (
          <EmptyState
            title='还没有标准'
            description='从一条最确定的期望开始，例如「step_1 的 HTTP 状态码等于 200」。'
            icon={Target}
            action={
              <Button size='sm' onClick={openCreate}>
                新建标准
              </Button>
            }
          />
        ) : (
          <div className='overflow-hidden rounded-xl border'>
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>标准</TableHead>
                  <TableHead>场景 / 环境</TableHead>
                  <TableHead>断言</TableHead>
                  <TableHead>来源</TableHead>
                  <TableHead>状态</TableHead>
                  <TableHead className='w-24 text-right'>操作</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {rows.map((row) => (
                  <TableRow key={row.standard_id}>
                    <TableCell>
                      <div className='flex flex-col gap-0.5'>
                        <span className='font-mono text-xs'>{row.standard_id}</span>
                        <span className='max-w-[260px] truncate text-sm'>
                          {row.business || '—'}
                        </span>
                      </div>
                    </TableCell>
                    <TableCell>
                      <div className='flex flex-col gap-0.5 text-sm'>
                        <span>{row.scene || '—'}</span>
                        <span className='font-mono text-xs text-muted-foreground'>
                          {row.env_id}
                        </span>
                      </div>
                    </TableCell>
                    <TableCell>
                      <div className='flex flex-col gap-0.5'>
                        <span className='font-mono text-xs'>{row.assertion.predicate}</span>
                        <span className='max-w-[360px] truncate text-xs text-muted-foreground'>
                          {row.assertion.step_id}
                          {row.assertion.field ? ` · ${row.assertion.field}` : ''}
                          {row.assertion.predicate === 'observation_present'
                            ? ''
                            : ` = ${JSON.stringify(row.assertion.expected)}`}
                        </span>
                      </div>
                    </TableCell>
                    <TableCell className='font-mono text-xs text-muted-foreground'>
                      {row.source_run_id || '—'}
                    </TableCell>
                    <TableCell>
                      <StatusBadge status={row.status} />
                    </TableCell>
                    <TableCell>
                      <div className='flex justify-end gap-1'>
                        <Button variant='ghost' size='icon' onClick={() => openEdit(row)}>
                          <Pencil className='size-4' />
                        </Button>
                        <Button
                          variant='ghost'
                          size='icon'
                          className='text-destructive'
                          onClick={() => {
                            if (window.confirm(`删除标准 ${row.standard_id}？软删，历史保留。`)) {
                              remove.mutate(row.standard_id)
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
      </Main>

      <Dialog open={open} onOpenChange={setOpen}>
        <DialogContent className='max-h-[90vh] overflow-y-auto sm:max-w-2xl'>
          <DialogHeader>
            <DialogTitle>{editing ? '编辑标准' : '新建标准'}</DialogTitle>
            <DialogDescription>
              大多数情况选「按接口」：写清楚一个接口（如 GET /api/v1/products）和期望。
              按步骤是旧格式，只有明确知道某次运行的步骤时才用。
            </DialogDescription>
          </DialogHeader>

          <div className='grid gap-4 py-2'>
            <div className='grid grid-cols-2 gap-3'>
              <Field label='标准 ID'>
                <Input
                  value={form.standard_id}
                  disabled={Boolean(editing)}
                  placeholder='checkout_status'
                  onChange={(event) => setForm({ ...form, standard_id: event.target.value })}
                />
              </Field>
              <Field label='被测环境'>
                <Select
                  value={form.env_id}
                  onValueChange={(value) => setForm({ ...form, env_id: value })}
                >
                  <SelectTrigger>
                    <SelectValue placeholder='选择环境' />
                  </SelectTrigger>
                  <SelectContent>
                    {envs.map((row: EnvironmentRow) => (
                      <SelectItem key={row.env_id} value={row.env_id}>
                        {row.name || row.env_id}
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
              </Field>
            </div>

            <div className='grid grid-cols-2 gap-3'>
              <Field label='场景'>
                <Input
                  value={form.scene}
                  placeholder='下单主链路'
                  onChange={(event) => setForm({ ...form, scene: event.target.value })}
                />
              </Field>
              <Field label='来源 run（可选）'>
                <Input
                  value={form.source_run_id}
                  placeholder='run_...'
                  onChange={(event) =>
                    setForm({ ...form, source_run_id: event.target.value })
                  }
                />
              </Field>
            </div>

            <Field label='业务表达' hint='给人看的一句话'>
              <Input
                value={form.business}
                placeholder='下单接口返回 200'
                onChange={(event) => setForm({ ...form, business: event.target.value })}
              />
            </Field>

            <div className='grid grid-cols-3 gap-3'>
              <Field label='判定什么'>
                <Select
                  value={form.predicate}
                  onValueChange={(value) => setForm({ ...form, predicate: value })}
                >
                  <SelectTrigger>
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value='status_eq'>状态码是</SelectItem>
                    <SelectItem value='field_eq'>字段等于</SelectItem>
                    <SelectItem value='field_present'>字段存在</SelectItem>
                    <SelectItem value='observation_present'>观测存在</SelectItem>
                  </SelectContent>
                </Select>
              </Field>
              <Field label='绑定方式'>
                <Select
                  value={form.binding}
                  onValueChange={(value) =>
                    setForm({ ...form, binding: value as FormState['binding'] })
                  }
                >
                  <SelectTrigger>
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value='operation'>按接口（推荐）</SelectItem>
                    <SelectItem value='step'>按步骤（旧格式）</SelectItem>
                  </SelectContent>
                </Select>
              </Field>
              {form.binding === 'operation' ? (
                <Field label='接口' hint='METHOD + 路径，如 GET /api/v1/products'>
                  <Input
                    value={form.operation}
                    placeholder='GET /api/v1/products'
                    onChange={(event) => setForm({ ...form, operation: event.target.value })}
                  />
                </Field>
              ) : (
                <Field label='步骤 ID' hint='来自某次运行的步骤'>
                  <Input
                    value={form.step_id}
                    placeholder='step_1'
                    onChange={(event) => setForm({ ...form, step_id: event.target.value })}
                  />
                </Field>
              )}
            </div>

            <div className='grid grid-cols-2 gap-3'>
              <Field label='字段 / 观测名' hint='状态码不需要；字段用 body_json.xxx'>
                <Input
                  value={form.field}
                  disabled={form.predicate === 'status_eq'}
                  placeholder={form.predicate === 'status_eq' ? '' : 'body_json.data.id'}
                  onChange={(event) => setForm({ ...form, field: event.target.value })}
                />
              </Field>
              <Field label='期望值' hint='状态码填数字；其它填字段值'>
                <Input
                  value={form.expected}
                  disabled={form.predicate === 'field_present' || form.predicate === 'observation_present'}
                  onChange={(event) => setForm({ ...form, expected: event.target.value })}
                />
              </Field>
            </div>

            <div className='grid grid-cols-2 gap-3'>
              <Field label='关联路径（可选）'>
                <Input
                  value={form.path}
                  placeholder='checkout/order'
                  onChange={(event) => setForm({ ...form, path: event.target.value })}
                />
              </Field>
              <Field label='状态'>
                <Select
                  value={form.status}
                  onValueChange={(value) => setForm({ ...form, status: value })}
                >
                  <SelectTrigger>
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value='active'>active</SelectItem>
                    <SelectItem value='disabled'>disabled</SelectItem>
                  </SelectContent>
                </Select>
              </Field>
            </div>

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
                try {
                  save.mutate()
                } catch (error) {
                  setFormError(errorText(error))
                }
              }}
              disabled={save.isPending}
            >
              {save.isPending ? '保存中…' : '保存'}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      <GenerateStandards open={generateOpen} onOpenChange={setGenerateOpen} />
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

function toPayload(form: FormState): StandardUpsert {
  const operation = form.binding === 'operation' ? form.operation.trim() : ''
  const stepId = form.binding === 'step' ? form.step_id.trim() : ''
  if (form.binding === 'operation' && !/^[A-Z]+ \/\S*$/.test(operation)) {
    throw new Error('接口写法：METHOD + 路径，例如 GET /api/v1/products。')
  }
  if (form.binding === 'step' && !stepId) {
    throw new Error('按步骤绑定时，步骤 ID 必填。')
  }
  const needsField =
    form.predicate === 'field_eq' ||
    form.predicate === 'field_present' ||
    form.predicate === 'observation_present'
  if (needsField && !form.field.trim()) {
    throw new Error('这个判定需要一个字段路径，例如 body_json.data.id。')
  }

  let expected: unknown = null
  if (form.predicate === 'status_eq') {
    const value = Number(form.expected)
    if (!Number.isFinite(value)) throw new Error('状态码必须是数字。')
    expected = value
  } else if (form.predicate === 'field_eq') {
    expected = parseLoose(form.expected)
  }

  return {
    standard_id: form.standard_id.trim(),
    env_id: form.env_id,
    scene: form.scene.trim(),
    business: form.business.trim(),
    assertion: {
      predicate: form.predicate,
      step_id: stepId,
      operation,
      field: form.predicate === 'status_eq' ? '' : form.field.trim(),
      expected,
    },
    source_run_id: form.source_run_id.trim(),
    note: form.note,
    path: form.path.trim(),
    status: form.status,
  }
}

function parseLoose(text: string): unknown {
  const value = text.trim()
  if (!value) return ''
  try {
    return JSON.parse(value) as unknown
  } catch {
    return value
  }
}

function errorText(error: unknown): string {
  if (error instanceof Error) return error.message
  return '操作失败，请重试。'
}
