import { useEffect, useMemo, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { AlertTriangle, Wand2 } from 'lucide-react'
import { toast } from 'sonner'
import { api, type StandardCandidate } from '@/lib/jagent'
import { Button } from '@/components/ui/button'
import { Checkbox } from '@/components/ui/checkbox'
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog'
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

/**
 * 从接口文档生成判定标准。
 *
 * 用户只有文档、也不知道标准该怎么写——所以这里不让他填断言：
 * 文档推导出「返回 200」「返回体包含 id」这种一句话，他只做勾选。
 *
 * 安全默认：只默认勾选读接口。写接口会真实改变环境，而且"状态码通过"不代表
 * "改对了"，所以写接口默认不勾，并明确警告。
 */
export function GenerateStandards({
  open,
  onOpenChange,
}: {
  open: boolean
  onOpenChange: (value: boolean) => void
}) {
  const queryClient = useQueryClient()
  const [specId, setSpecId] = useState('')
  const [selected, setSelected] = useState<Record<string, boolean>>({})

  const specs = useQuery({ queryKey: ['specs'], queryFn: () => api.listSpecs() })
  const candidates = useQuery({
    queryKey: ['standard-candidates', specId],
    queryFn: () => api.specStandardCandidates(specId),
    enabled: Boolean(specId),
    retry: false,
  })
  const specRows = specs.data?.specs ?? []
  const rows = useMemo<StandardCandidate[]>(() => candidates.data?.candidates ?? [], [candidates.data])
  const readRows = useMemo(() => rows.filter((row) => !row.write), [rows])
  const writeRows = useMemo(() => rows.filter((row) => row.write), [rows])

  useEffect(() => {
    if (!candidates.data) return
    // 默认只勾读接口：安全、且不会替用户承诺"写操作验证"。
    setSelected(
      Object.fromEntries(candidates.data.candidates.filter((row) => !row.write).map((row) => [row.standard_id, true])),
    )
  }, [candidates.data])

  useEffect(() => {
    if (!specId && specRows.length > 0) setSpecId(specRows[0].spec_id)
  }, [specId, specRows])

  const chosen = rows.filter((row) => selected[row.standard_id])
  const chosenWrites = chosen.filter((row) => row.write).length

  const save = useMutation({
    mutationFn: () => api.addStandardsBulk(specId, chosen),
    onSuccess: (result) => {
      toast.success(
        `已创建 ${result.created.length} 条` +
          (result.skipped.length ? `，跳过 ${result.skipped.length} 条（已存在）` : '') +
          (result.failed.length ? `，失败 ${result.failed.length} 条` : ''),
      )
      void queryClient.invalidateQueries({ queryKey: ['standards'] })
      onOpenChange(false)
    },
    onError: (error) => toast.error(String(error)),
  })

  function toggle(standardId: string, value: boolean) {
    setSelected((current) => ({ ...current, [standardId]: value }))
  }

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className='max-h-[92vh] overflow-y-auto sm:max-w-3xl'>
        <DialogHeader>
          <DialogTitle className='flex items-center gap-2'>
            <Wand2 className='size-4' />
            从接口文档生成判定标准
          </DialogTitle>
          <DialogDescription>
            你不需要会写断言。下面是从文档推出来的"最低标准"：接口返回什么状态码、返回体里有哪些字段。
            勾选你认可的，保存后它们就成为判定标准。
          </DialogDescription>
        </DialogHeader>

        <div className='space-y-3'>
          <div className='space-y-1.5'>
            <Label className='text-xs'>接口文档</Label>
            {specRows.length === 0 ? (
              <p className='text-sm text-muted-foreground'>还没有接口文档。先到「接口文档」导入一份。</p>
            ) : (
              <Select value={specId} onValueChange={setSpecId}>
                <SelectTrigger className='w-full'>
                  <SelectValue placeholder='选择接口文档' />
                </SelectTrigger>
                <SelectContent>
                  {specRows.map((spec) => (
                    <SelectItem key={spec.spec_id} value={spec.spec_id}>
                      {spec.name || spec.spec_id}（{spec.operation_count} 个接口）
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            )}
          </div>

          {specId ? (
            candidates.error ? (
              <p className='text-sm text-destructive'>{String(candidates.error)}</p>
            ) : candidates.isPending ? (
              <p className='text-sm text-muted-foreground'>正在从文档推导…</p>
            ) : rows.length === 0 ? (
              <p className='text-sm text-muted-foreground'>这份文档里没有可自动生成的标准。</p>
            ) : (
              <>
                <CandidateTable rows={readRows} selected={selected} onToggle={toggle} title='读接口（安全）' />
                {writeRows.length > 0 ? (
                  <div className='space-y-2 rounded-lg border border-amber-300 bg-amber-50/60 p-3 dark:border-amber-900 dark:bg-amber-950/30'>
                    <p className='flex items-center gap-2 text-sm font-medium'>
                      <AlertTriangle className='size-4 text-amber-600' />
                      写接口：会真实改变被测环境
                    </p>
                    <p className='text-xs text-muted-foreground'>
                      这些操作会创建/修改/删除数据。勾选后只验证状态码——它说明请求被接受，不说明改对了。
                      建议先用读接口建立基线；写操作的"读回验证"后续再支持。
                    </p>
                    <CandidateTable rows={writeRows} selected={selected} onToggle={toggle} title='' />
                  </div>
                ) : null}
              </>
            )
          ) : null}
        </div>

        <DialogFooter className='items-center gap-2 sm:justify-between'>
          <span className='text-xs text-muted-foreground'>
            已选 {chosen.length} 条
            {chosenWrites > 0 ? `（其中 ${chosenWrites} 条是写操作）` : ''}
          </span>
          <div className='flex gap-2'>
            <Button variant='outline' onClick={() => onOpenChange(false)}>
              取消
            </Button>
            <Button onClick={() => save.mutate()} disabled={!specId || chosen.length === 0 || save.isPending}>
              {save.isPending ? '保存中…' : '保存选中的标准'}
            </Button>
          </div>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}

function CandidateTable({
  rows,
  selected,
  onToggle,
  title,
}: {
  rows: StandardCandidate[]
  selected: Record<string, boolean>
  onToggle: (standardId: string, value: boolean) => void
  title: string
}) {
  if (rows.length === 0) return null
  return (
    <div className='space-y-1'>
      {title ? <p className='text-xs font-medium text-muted-foreground'>{title}</p> : null}
      <div className='overflow-hidden rounded-lg border'>
        <Table>
          <TableHeader>
            <TableRow>
              <TableHead className='w-10' />
              <TableHead>期望</TableHead>
              <TableHead>接口</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {rows.map((row) => (
              <TableRow key={row.standard_id}>
                <TableCell>
                  <Checkbox
                    checked={Boolean(selected[row.standard_id])}
                    onCheckedChange={(value) => onToggle(row.standard_id, Boolean(value))}
                  />
                </TableCell>
                <TableCell className='text-sm'>{row.business}</TableCell>
                <TableCell className='font-mono text-xs text-muted-foreground'>{row.operation}</TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      </div>
    </div>
  )
}
