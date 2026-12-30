import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Save, Sparkles, Trash2 } from 'lucide-react'
import { toast } from 'sonner'
import {
  api,
  friendlyErrorMessage,
  type StudioProject,
  type StudioTestCase,
} from '@/lib/jagent'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Switch } from '@/components/ui/switch'
import { Textarea } from '@/components/ui/textarea'

const CATEGORIES = [
  ['positive', '正向流程'],
  ['negative', '异常校验'],
  ['boundary', '边界极值'],
  ['security', '未鉴权/安全'],
] as const

export function CaseStudioTab({ project }: { project: StudioProject }) {
  const qc = useQueryClient()
  const casesQuery = useQuery({
    queryKey: ['studio-cases', project.id],
    queryFn: () => api.getStudioCases(project.id),
  })

  const [selectedOps, setSelectedOps] = useState<string[]>([])
  const [cats, setCats] = useState<string[]>([
    'positive',
    'negative',
    'boundary',
    'security',
  ])
  const [instructions, setInstructions] = useState('')
  const [drafts, setDrafts] = useState<StudioTestCase[] | null>(null)

  const cases = drafts ?? casesQuery.data?.cases ?? []

  const genMut = useMutation({
    mutationFn: async () => {
      const res = await api.generateStudioCases(project.id, {
        operation_ids: selectedOps,
        categories: cats,
        custom_instructions: instructions.trim(),
      })
      const merged = [...cases, ...res.cases]
      await api.saveStudioCases(project.id, merged)
      return { generated: res.cases.length, merged }
    },
    onSuccess: (res) => {
      setDrafts(null)
      void qc.invalidateQueries({ queryKey: ['studio-cases', project.id] })
      toast.success(`已生成并自动保存 ${res.generated} 条用例`)
    },
    onError: (err) => toast.error(friendlyErrorMessage(err)),
  })

  const saveMut = useMutation({
    mutationFn: () => api.saveStudioCases(project.id, cases),
    onSuccess: (res) => {
      setDrafts(null)
      toast.success(`已保存 ${res.cases.length} 条用例到测试套件`)
      void qc.invalidateQueries({ queryKey: ['studio-cases', project.id] })
    },
    onError: (err) => toast.error(friendlyErrorMessage(err)),
  })

  const toggleOp = (oid: string) => {
    setSelectedOps((prev) =>
      prev.includes(oid) ? prev.filter((x) => x !== oid) : [...prev, oid]
    )
  }

  const toggleCat = (c: string) => {
    setCats((prev) =>
      prev.includes(c) ? prev.filter((x) => x !== c) : [...prev, c]
    )
  }

  const updateCase = (idx: number, patch: Partial<StudioTestCase>) => {
    setDrafts(cases.map((c, i) => (i === idx ? { ...c, ...patch } : c)))
  }

  return (
    <div className='grid gap-4 lg:grid-cols-[340px_1fr]'>
      <Card>
        <CardHeader className='pb-3'>
          <CardTitle className='flex items-center gap-2 text-sm'>
            <Sparkles className='size-4' />
            AI 用例生成工坊
          </CardTitle>
        </CardHeader>
        <CardContent className='space-y-3 text-xs'>
          <div className='space-y-1.5'>
            <Label>覆盖维度</Label>
            <div className='flex flex-wrap gap-1.5'>
              {CATEGORIES.map(([key, label]) => (
                <Button
                  key={key}
                  size='sm'
                  variant={cats.includes(key) ? 'default' : 'outline'}
                  className='h-7 px-2 text-xs'
                  onClick={() => toggleCat(key)}
                >
                  {label}
                </Button>
              ))}
            </div>
          </div>

          <div className='space-y-1'>
            <Label>自定义业务约束（可选）</Label>
            <Textarea
              rows={3}
              className='text-xs'
              placeholder='例如：金额单位为分（1990），先登录提取 access_token...'
              value={instructions}
              onChange={(e) => setInstructions(e.target.value)}
            />
          </div>

          <div className='space-y-1'>
            <Label>
              限定接口（不选则生成前 12 个 / 全量：{selectedOps.length} 个已选）
            </Label>
            <div className='max-h-56 space-y-1 overflow-y-auto rounded border p-2'>
              {project.operations.map((op) => {
                const active = selectedOps.includes(op.operation_id)
                return (
                  <button
                    key={op.operation_id}
                    type='button'
                    onClick={() => toggleOp(op.operation_id)}
                    className={`flex w-full items-center gap-2 rounded px-2 py-1 text-left text-[11px] ${
                      active ? 'bg-primary/10 font-medium' : 'hover:bg-muted'
                    }`}
                  >
                    <Badge variant='outline' className='font-mono text-[10px]'>
                      {op.method}
                    </Badge>
                    <span className='truncate font-mono'>{op.path}</span>
                  </button>
                )
              })}
            </div>
          </div>

          <Button
            size='sm'
            className='w-full gap-1.5'
            disabled={genMut.isPending || project.operations.length === 0}
            onClick={() => genMut.mutate()}
          >
            <Sparkles className='size-3.5' />
            {genMut.isPending ? '正在生成用例...' : '使用 BYO-LLM 生成用例'}
          </Button>
        </CardContent>
      </Card>

      <Card>
        <CardHeader className='flex-row items-center justify-between gap-2 pb-3'>
          <CardTitle className='text-sm'>
            待审核测试套件（{cases.length} 条）
          </CardTitle>
          <div className='flex items-center gap-2'>
            {cases.length > 0 ? (
              <Button
                size='sm'
                variant='outline'
                onClick={() => setDrafts([])}
              >
                清空
              </Button>
            ) : null}
            <Button
              size='sm'
              className='gap-1.5'
              disabled={saveMut.isPending || cases.length === 0}
              onClick={() => saveMut.mutate()}
            >
              <Save className='size-3.5' />
              保存套件
            </Button>
          </div>
        </CardHeader>
        <CardContent className='max-h-[540px] space-y-2.5 overflow-y-auto text-xs'>
          {cases.length === 0 ? (
            <p className='py-10 text-center text-muted-foreground'>
              暂无用例，请在左侧选择接口并点击生成。
            </p>
          ) : (
            cases.map((c, idx) => (
              <div key={c.id} className='space-y-2 rounded-md border p-3'>
                <div className='flex items-center justify-between gap-2'>
                  <div className='flex min-w-0 items-center gap-2'>
                    <Switch
                      checked={c.enabled}
                      onCheckedChange={(v) => updateCase(idx, { enabled: v })}
                    />
                    <Badge variant='secondary' className='text-[10px]'>
                      {c.category}
                    </Badge>
                    <Badge
                      variant={c.is_write ? 'destructive' : 'outline'}
                      className='font-mono text-[10px]'
                    >
                      {c.method}
                    </Badge>
                    <Input
                      className='h-7 w-56 text-xs'
                      value={c.name}
                      onChange={(e) =>
                        updateCase(idx, { name: e.target.value })
                      }
                    />
                  </div>
                  <Button
                    size='sm'
                    variant='ghost'
                    className='h-7 px-2 text-destructive'
                    onClick={() =>
                      setDrafts(cases.filter((_, i) => i !== idx))
                    }
                  >
                    <Trash2 className='size-3.5' />
                  </Button>
                </div>
                <div className='flex items-center gap-2 font-mono text-[11px] text-muted-foreground'>
                  <span>路径: {c.path}</span>
                  <span>·</span>
                  <span>需鉴权: {c.requires_auth ? '是' : '否'}</span>
                </div>
                {c.body !== null && c.body !== undefined ? (
                  <Textarea
                    rows={2}
                    className='font-mono text-[11px]'
                    value={JSON.stringify(c.body, null, 2)}
                    onChange={(e) => {
                      try {
                        updateCase(idx, { body: JSON.parse(e.target.value) })
                      } catch {
                        // 等待完整 JSON 输入
                      }
                    }}
                  />
                ) : null}
              </div>
            ))
          )}
        </CardContent>
      </Card>
    </div>
  )
}
