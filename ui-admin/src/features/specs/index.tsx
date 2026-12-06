import { useRef, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { FileJson, Plus, Trash2 } from 'lucide-react'
import { toast } from 'sonner'
import { api, type OperationView, type SpecMeta } from '@/lib/jagent'
import { AppHeader } from '@/components/layout/app-header'
import { Main } from '@/components/layout/main'
import { PageHeader } from '@/components/page-header'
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

type SpecFormat = 'auto' | 'openapi3' | 'swagger2' | 'postman2'

export function Specs() {
  const queryClient = useQueryClient()
  const fileRef = useRef<HTMLInputElement>(null)
  const specs = useQuery({ queryKey: ['specs'], queryFn: () => api.listSpecs() })
  const environments = useQuery({
    queryKey: ['environments'],
    queryFn: () => api.listEnvironments(),
    staleTime: 30_000,
  })
  const [open, setOpen] = useState(false)
  const [content, setContent] = useState('')
  const [name, setName] = useState('')
  const [envId, setEnvId] = useState('')
  const [format, setFormat] = useState<SpecFormat>('auto')
  const [businessRules, setBusinessRules] = useState('')
  const [formError, setFormError] = useState<string | null>(null)
  const [selected, setSelected] = useState<SpecMeta | null>(null)
  const [rulesSpec, setRulesSpec] = useState<SpecMeta | null>(null)
  const [rulesText, setRulesText] = useState('')
  const [rulesError, setRulesError] = useState<string | null>(null)
  const [rulesOpen, setRulesOpen] = useState(false)

  const envs = environments.data?.environments ?? []
  const active = environments.data?.active ?? ''
  const rows = specs.data?.specs ?? []
  const operations = useQuery({
    queryKey: ['spec-operations', selected?.spec_id],
    queryFn: () => api.specOperations(selected!.spec_id),
    enabled: Boolean(selected),
    retry: false,
  })

  const save = useMutation({
    mutationFn: () =>
      api.createSpec({
        content,
        name: name.trim(),
        env_id: envId || active || envs[0]?.env_id || '',
        format: format === 'auto' ? null : format,
        business_rules: businessRules,
      }),
    onSuccess: () => {
      toast.success('API 文档已导入')
      setOpen(false)
      setContent('')
      setName('')
      setBusinessRules('')
      setFormError(null)
      void queryClient.invalidateQueries({ queryKey: ['specs'] })
    },
    onError: (error) => setFormError(errorText(error)),
  })

  const remove = useMutation({
    mutationFn: (specId: string) => api.deleteSpec(specId),
    onSuccess: () => {
      toast.success('Spec 已删除')
      void queryClient.invalidateQueries({ queryKey: ['specs'] })
    },
    onError: (error) => toast.error(errorText(error)),
  })

  const saveRules = useMutation({
    mutationFn: () => api.updateBusinessRules(rulesSpec!.spec_id, rulesText),
    onSuccess: () => {
      toast.success('业务规则已保存；下一次 AI 设计会读取它')
      setRulesOpen(false)
      setRulesSpec(null)
      setRulesError(null)
      void queryClient.invalidateQueries({ queryKey: ['specs'] })
    },
    onError: (error) => setRulesError(errorText(error)),
  })

  async function openRules(spec: SpecMeta) {
    setRulesSpec(spec)
    setRulesOpen(true)
    setRulesText('')
    setRulesError(null)
    try {
      const result = await api.businessRules(spec.spec_id)
      setRulesText(result.business_rules)
    } catch (error) {
      setRulesError(errorText(error))
    }
  }

  return (
    <>
      <AppHeader />
      <Main fluid className='flex flex-1 flex-col gap-6'>
        <PageHeader
          title='接口文档'
          description='它有哪些接口。上传 OpenAPI / Swagger / Postman，解析成接口清单；下一步去「检查项」说清什么算对。'
          actions={
            <Button onClick={() => setOpen(true)}>
              <Plus className='size-4' />
              导入文档
            </Button>
          }
        />

        {specs.error ? (
          <ErrorState message={errorText(specs.error)} onRetry={() => void specs.refetch()} />
        ) : specs.isPending ? (
          <p className='text-sm text-muted-foreground'>读取中…</p>
        ) : rows.length === 0 ? (
          <EmptyState
            title='还没有 API 文档'
            description='先导入一份 OpenAPI、Swagger 或 Postman Collection，再去「检查项」生成要跑的内容。'
            icon={FileJson}
            action={
              <Button size='sm' onClick={() => setOpen(true)}>
                导入文档
              </Button>
            }
          />
        ) : (
          <div className='overflow-hidden rounded-xl border'>
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>文档</TableHead>
                  <TableHead>格式</TableHead>
                  <TableHead>环境</TableHead>
                  <TableHead>接口数</TableHead>
                  <TableHead className='w-28 text-right'>操作</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {rows.map((row) => (
                  <TableRow key={row.spec_id}>
                    <TableCell>
                      <div className='flex flex-col gap-0.5'>
                        <span className='font-medium'>{row.name || row.spec_id}</span>
                        <span className='font-mono text-xs text-muted-foreground'>{row.spec_id}</span>
                      </div>
                    </TableCell>
                    <TableCell className='text-sm'>{row.format}</TableCell>
                    <TableCell className='font-mono text-xs'>{row.env_id}</TableCell>
                    <TableCell className='text-sm'>{row.operation_count}</TableCell>
                    <TableCell>
                      <div className='flex justify-end gap-1'>
                        <Button variant='ghost' size='sm' onClick={() => void openRules(row)}>
                          业务规则
                        </Button>
                        <Button variant='ghost' size='sm' onClick={() => setSelected(row)}>
                          接口
                        </Button>
                        <Button
                          variant='ghost'
                          size='icon'
                          className='text-destructive'
                          onClick={() => {
                            if (window.confirm(`删除 ${row.name || row.spec_id}？`)) {
                              remove.mutate(row.spec_id)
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
        <DialogContent className='max-h-[92vh] overflow-y-auto sm:max-w-3xl'>
          <DialogHeader>
            <DialogTitle>导入 API 文档</DialogTitle>
            <DialogDescription>
              支持 OpenAPI 3、Swagger 2、Postman Collection v2（JSON/YAML），以及 Markdown/纯文本（LLM 解析）。业务规则会随文档保存，供 AI 设计测试使用。
            </DialogDescription>
          </DialogHeader>
          <div className='grid gap-4 py-2'>
            <div className='grid grid-cols-2 gap-3'>
              <Field label='名称'>
                <Input value={name} placeholder='Store API' onChange={(event) => setName(event.target.value)} />
              </Field>
              <Field label='被测环境'>
                <Select value={envId || active} onValueChange={setEnvId}>
                  <SelectTrigger>
                    <SelectValue placeholder='选择环境' />
                  </SelectTrigger>
                  <SelectContent>
                    {envs.map((env) => (
                      <SelectItem key={env.env_id} value={env.env_id}>
                        {env.name || env.env_id}
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
              </Field>
            </div>
            <div className='grid grid-cols-2 gap-3'>
              <Field label='格式' hint='auto 会按内容识别'>
                <Select value={format} onValueChange={(value) => setFormat(value as SpecFormat)}>
                  <SelectTrigger>
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value='auto'>自动识别</SelectItem>
                    <SelectItem value='openapi3'>OpenAPI 3</SelectItem>
                    <SelectItem value='swagger2'>Swagger 2</SelectItem>
                    <SelectItem value='postman2'>Postman v2</SelectItem>
                  </SelectContent>
                </Select>
              </Field>
              <Field label='文件' hint='选择后填充下方内容'>
                <input
                  ref={fileRef}
                  type='file'
                  accept='.json,.yaml,.yml,.md,.txt'
                  className='block w-full text-sm text-muted-foreground'
                  onChange={(event) => {
                    const file = event.target.files?.[0]
                    if (!file) return
                    void file.text().then((text) => setContent(text))
                    if (!name) setName(file.name.replace(/\.(json|ya?ml)$/i, ''))
                  }}
                />
              </Field>
            </div>
            <Field label='文档内容' hint='JSON 或 YAML'>
              <Textarea
                rows={10}
                value={content}
                placeholder='粘贴 OpenAPI / Swagger / Postman 文档…'
                onChange={(event) => setContent(event.target.value)}
              />
            </Field>
            <Field label='业务规则（可选）' hint='例如订单金额、库存、支付状态；AI 设计会读取它'>
              <Textarea
                rows={5}
                value={businessRules}
                placeholder='下单金额 = 小计 + 运费；支付成功后订单状态必须是 paid…'
                onChange={(event) => setBusinessRules(event.target.value)}
              />
            </Field>
            {formError ? <p className='text-sm text-destructive'>{formError}</p> : null}
          </div>
          <DialogFooter>
            <Button variant='outline' onClick={() => setOpen(false)}>
              取消
            </Button>
            <Button onClick={() => save.mutate()} disabled={save.isPending || !content.trim()}>
              {save.isPending ? '解析中…' : '导入'}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      <Dialog open={rulesOpen} onOpenChange={setRulesOpen}>
        <DialogContent className='max-h-[92vh] overflow-y-auto sm:max-w-3xl'>
          <DialogHeader>
            <DialogTitle>业务规则 · {rulesSpec?.name || rulesSpec?.spec_id}</DialogTitle>
            <DialogDescription>
              这里是人维护的测试意图：业务不变量、金额/库存规则、认证流程。AI 设计会读取它，但不会改它。
            </DialogDescription>
          </DialogHeader>
          <div className='space-y-2 py-2'>
            <Textarea
              rows={16}
              value={rulesText}
              onChange={(event) => setRulesText(event.target.value)}
              placeholder='例如：下单金额 = 小计 + 运费；支付成功后订单状态必须是 paid；取消已支付订单需要退款。'
            />
            {rulesError ? <p className='text-sm text-destructive'>{rulesError}</p> : null}
          </div>
          <DialogFooter>
            <Button variant='outline' onClick={() => setRulesOpen(false)}>
              取消
            </Button>
            <Button onClick={() => saveRules.mutate()} disabled={saveRules.isPending}>
              {saveRules.isPending ? '保存中…' : '保存业务规则'}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      <Dialog open={Boolean(selected)} onOpenChange={(value) => !value && setSelected(null)}>
        <DialogContent className='max-h-[92vh] overflow-y-auto sm:max-w-4xl'>
          <DialogHeader>
            <DialogTitle>{selected?.name || selected?.spec_id}</DialogTitle>
            <DialogDescription>可测试的 operation。测试计划只能引用这些接口。</DialogDescription>
          </DialogHeader>
          {operations.error ? (
            <ErrorState message={errorText(operations.error)} />
          ) : operations.isPending ? (
            <p className='text-sm text-muted-foreground'>读取中…</p>
          ) : (
            <div className='overflow-hidden rounded-xl border'>
              <Table>
                <TableHeader>
                  <TableRow>
                    <TableHead>Operation</TableHead>
                    <TableHead>方法 / 路径</TableHead>
                    <TableHead>说明</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {(operations.data?.operations ?? []).map((operation: OperationView) => (
                    <TableRow key={operation.operation_id}>
                      <TableCell className='font-mono text-xs'>{operation.operation_id}</TableCell>
                      <TableCell className='font-mono text-xs'>
                        {operation.method} {operation.path}
                      </TableCell>
                      <TableCell className='max-w-[480px] truncate text-sm text-muted-foreground'>
                        {operation.summary || '—'}
                      </TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
            </div>
          )}
        </DialogContent>
      </Dialog>
    </>
  )
}

function Field({ label, hint, children }: { label: string; hint?: string; children: React.ReactNode }) {
  return (
    <div className='space-y-1.5'>
      <Label className='text-xs'>{label}</Label>
      {children}
      {hint ? <p className='text-xs text-muted-foreground'>{hint}</p> : null}
    </div>
  )
}

function errorText(error: unknown): string {
  if (error instanceof Error) return error.message
  return '操作失败，请重试。'
}
