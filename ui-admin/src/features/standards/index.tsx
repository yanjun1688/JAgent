import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { FileText, Plus, Trash2 } from 'lucide-react'
import { toast } from 'sonner'
import { api, type StandardDoc } from '@/lib/jagent'
import { formatVerdictAt } from '@/lib/verdicts'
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
import { Textarea } from '@/components/ui/textarea'
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from '@/components/ui/table'

type Editor = { name: string; content: string; isNew: boolean }

const EXAMPLE = `# 订单

- 支付成功后，订单详情里的 status 必须是 PAID。
- 创建订单后，返回的 order_id 必须能在订单详情里查到。
- 商品列表不能为空。`

/**
 * 判定标准 = 文档。
 *
 * 用户写人话（markdown），不写断言。执行完成后由 AI 读文档 + 证据判断
 * 过/不过/判不了，并引用文档里的句子。没有文档时，系统会说"无法判定"。
 */
export function Standards() {
  const queryClient = useQueryClient()
  const docs = useQuery({ queryKey: ['standard-docs'], queryFn: () => api.listStandardDocs() })
  const [editor, setEditor] = useState<Editor | null>(null)
  const [error, setError] = useState<string | null>(null)
  const rows = docs.data?.docs ?? []

  const save = useMutation({
    mutationFn: () => api.saveStandardDoc(editor!.name.trim(), editor!.content),
    onSuccess: () => {
      toast.success('标准文档已保存')
      setEditor(null)
      setError(null)
      void queryClient.invalidateQueries({ queryKey: ['standard-docs'] })
    },
    onError: (cause) => setError(String(cause)),
  })

  const remove = useMutation({
    mutationFn: (name: string) => api.deleteStandardDoc(name),
    onSuccess: () => {
      toast.success('标准文档已删除')
      void queryClient.invalidateQueries({ queryKey: ['standard-docs'] })
    },
    onError: (cause) => toast.error(String(cause)),
  })

  async function openEdit(doc: StandardDoc) {
    setError(null)
    try {
      const full = await api.getStandardDoc(doc.name)
      setEditor({ name: full.doc.name, content: full.doc.content ?? '', isNew: false })
    } catch (cause) {
      toast.error(String(cause))
    }
  }

  return (
    <>
      <AppHeader />
      <Main fluid className='flex flex-1 flex-col gap-6'>
        <PageHeader
          title='判定标准'
          description='写一份文档说明"什么算对"。执行后由 AI 按文档判断：符合 / 不符合 / 判不了。没有文档时，系统只会说无法判定。'
          actions={
            <Button onClick={() => { setError(null); setEditor({ name: '', content: EXAMPLE, isNew: true }) }}>
              <Plus className='size-4' />
              新建标准文档
            </Button>
          }
        />

        {docs.error ? (
          <ErrorState message={String(docs.error)} onRetry={() => void docs.refetch()} />
        ) : docs.isPending ? (
          <p className='text-sm text-muted-foreground'>读取中…</p>
        ) : rows.length === 0 ? (
          <EmptyState
            title='还没有判定标准文档'
            description='不用写断言。写人话就行，例如："支付成功后，订单状态必须是 PAID"。'
            icon={FileText}
            action={
              <Button size='sm' onClick={() => { setError(null); setEditor({ name: '', content: EXAMPLE, isNew: true }) }}>
                写第一份
              </Button>
            }
          />
        ) : (
          <div className='overflow-hidden rounded-xl border'>
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>文档</TableHead>
                  <TableHead className='text-right'>字数</TableHead>
                  <TableHead className='text-right'>更新</TableHead>
                  <TableHead className='w-28 text-right'>操作</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {rows.map((doc) => (
                  <TableRow key={doc.name}>
                    <TableCell>
                      <button type='button' className='text-left' onClick={() => void openEdit(doc)}>
                        <span className='block font-medium'>{doc.title}</span>
                        <span className='font-mono text-xs text-muted-foreground'>{doc.name}</span>
                      </button>
                    </TableCell>
                    <TableCell className='text-right font-mono text-xs'>{doc.chars ?? 0}</TableCell>
                    <TableCell className='text-right text-xs text-muted-foreground'>
                      {formatVerdictAt(doc.updated_at)}
                    </TableCell>
                    <TableCell>
                      <div className='flex justify-end gap-1'>
                        <Button variant='ghost' size='sm' onClick={() => void openEdit(doc)}>
                          编辑
                        </Button>
                        <Button
                          variant='ghost'
                          size='icon'
                          className='text-destructive'
                          onClick={() => {
                            if (window.confirm(`删除标准文档 ${doc.name}？`)) remove.mutate(doc.name)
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

      <Dialog open={Boolean(editor)} onOpenChange={(value) => !value && setEditor(null)}>
        <DialogContent className='max-h-[92vh] overflow-y-auto sm:max-w-3xl'>
          <DialogHeader>
            <DialogTitle>{editor?.isNew ? '新建标准文档' : '编辑标准文档'}</DialogTitle>
            <DialogDescription>
              写人话就行。AI 会引用你写的句子来判断，不要写测试代码或断言。
            </DialogDescription>
          </DialogHeader>
          {editor ? (
            <div className='space-y-3'>
              <div className='space-y-1.5'>
                <Label className='text-xs'>文档名</Label>
                <Input
                  value={editor.name}
                  disabled={!editor.isNew}
                  placeholder='orders'
                  onChange={(event) => setEditor({ ...editor, name: event.target.value })}
                />
                <p className='text-xs text-muted-foreground'>
                  小写字母/数字/连字符，例如 orders、auth-flow。
                </p>
              </div>
              <div className='space-y-1.5'>
                <Label className='text-xs'>内容</Label>
                <Textarea
                  rows={14}
                  value={editor.content}
                  onChange={(event) => setEditor({ ...editor, content: event.target.value })}
                />
              </div>
              {error ? <p className='text-sm text-destructive'>{error}</p> : null}
            </div>
          ) : null}
          <DialogFooter>
            <Button variant='outline' onClick={() => setEditor(null)}>
              取消
            </Button>
            <Button
              onClick={() => save.mutate()}
              disabled={!editor || !editor.name.trim() || !editor.content.trim() || save.isPending}
            >
              {save.isPending ? '保存中…' : '保存'}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </>
  )
}
