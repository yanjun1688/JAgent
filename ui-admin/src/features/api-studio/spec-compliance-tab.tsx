import { useState } from 'react'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { FileUp, ShieldCheck } from 'lucide-react'
import ReactMarkdown from 'react-markdown'
import remarkGfm from 'remark-gfm'
import { toast } from 'sonner'
import {
  api,
  friendlyErrorMessage,
  type StudioProject,
} from '@/lib/jagent'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Textarea } from '@/components/ui/textarea'

export function SpecComplianceTab({ project }: { project: StudioProject }) {
  const qc = useQueryClient()
  const [mode, setMode] = useState<'url' | 'local_path' | 'paste'>('url')
  const [url, setUrl] = useState(
    project.base_url ? `${project.base_url}/api/schema/` : ''
  )
  const [localPath, setLocalPath] = useState('')
  const [paste, setPaste] = useState('')
  const [q, setQ] = useState('')

  const importMut = useMutation({
    mutationFn: () =>
      api.importStudioSpec(project.id, {
        mode,
        url: url.trim(),
        path: localPath.trim(),
        content: paste,
      }),
    onSuccess: (updated) => {
      toast.success(`已导入 ${updated.operations.length} 个接口契约`)
      void qc.invalidateQueries({ queryKey: ['studio-projects'] })
    },
    onError: (err) => toast.error(friendlyErrorMessage(err)),
  })

  const auditMut = useMutation({
    mutationFn: () => api.runStudioCompliance(project.id),
    onSuccess: (res) => {
      toast.success(`合规审计完成：${res.score} 分`)
      void qc.invalidateQueries({ queryKey: ['studio-projects'] })
    },
    onError: (err) => toast.error(friendlyErrorMessage(err)),
  })

  const ops = project.operations.filter((op) => {
    const needle = q.trim().toLowerCase()
    if (!needle) return true
    return (
      op.path.toLowerCase().includes(needle) ||
      op.summary.toLowerCase().includes(needle) ||
      op.method.toLowerCase().includes(needle)
    )
  })
  const comp = project.compliance

  return (
    <div className='space-y-4'>
      <Card>
        <CardHeader className='pb-3'>
          <CardTitle className='flex items-center gap-2 text-sm'>
            <FileUp className='size-4' />
            导入 OpenAPI / Swagger 契约
          </CardTitle>
        </CardHeader>
        <CardContent className='space-y-3 text-xs'>
          <div className='flex flex-wrap gap-2'>
            {(
              [
                ['url', 'Schema URL'],
                ['local_path', '本地文件路径'],
                ['paste', '粘贴 YAML / JSON'],
              ] as const
            ).map(([k, label]) => (
              <Button
                key={k}
                size='sm'
                variant={mode === k ? 'default' : 'outline'}
                onClick={() => setMode(k)}
              >
                {label}
              </Button>
            ))}
          </div>
          {mode === 'url' ? (
            <div className='flex gap-2'>
              <Input
                className='h-8 font-mono text-xs'
                value={url}
                onChange={(e) => setUrl(e.target.value)}
                placeholder='http://127.0.0.1:8100/api/schema/'
              />
              <Button
                size='sm'
                disabled={importMut.isPending || !url.trim()}
                onClick={() => importMut.mutate()}
              >
                导入
              </Button>
            </div>
          ) : mode === 'local_path' ? (
            <div className='flex gap-2'>
              <Input
                className='h-8 font-mono text-xs'
                value={localPath}
                onChange={(e) => setLocalPath(e.target.value)}
                placeholder='D:\Project\JAgent_store\openapi.yaml'
              />
              <Button
                size='sm'
                disabled={importMut.isPending || !localPath.trim()}
                onClick={() => importMut.mutate()}
              >
                导入
              </Button>
            </div>
          ) : (
            <div className='space-y-2'>
              <Textarea
                rows={5}
                className='font-mono text-xs'
                value={paste}
                onChange={(e) => setPaste(e.target.value)}
                placeholder='粘贴 OpenAPI 3.0 JSON 或 YAML...'
              />
              <Button
                size='sm'
                disabled={importMut.isPending || !paste.trim()}
                onClick={() => importMut.mutate()}
              >
                解析并导入
              </Button>
            </div>
          )}
        </CardContent>
      </Card>

      <div className='grid gap-4 lg:grid-cols-[1.2fr_1fr]'>
        <Card>
          <CardHeader className='flex-row items-center justify-between gap-2 pb-3'>
            <CardTitle className='text-sm'>
              接口清单（{ops.length}/{project.operations.length}）
            </CardTitle>
            <Input
              className='h-8 w-52 text-xs'
              placeholder='搜索路径、方法或摘要...'
              value={q}
              onChange={(e) => setQ(e.target.value)}
            />
          </CardHeader>
          <CardContent className='max-h-[420px] space-y-1.5 overflow-y-auto text-xs'>
            {ops.length === 0 ? (
              <p className='py-6 text-center text-muted-foreground'>
                请先在上方导入 OpenAPI 契约。
              </p>
            ) : (
              ops.map((op) => (
                <div
                  key={`${op.method}-${op.path}-${op.operation_id}`}
                  className='flex items-center justify-between gap-2 rounded-md border px-2.5 py-2'
                >
                  <div className='min-w-0'>
                    <div className='flex items-center gap-2'>
                      <Badge
                        variant={op.is_write ? 'destructive' : 'secondary'}
                        className='font-mono text-[10px]'
                      >
                        {op.method}
                      </Badge>
                      <span className='truncate font-mono text-[11px]'>
                        {op.path}
                      </span>
                    </div>
                    <p className='truncate text-[11px] text-muted-foreground'>
                      {op.summary || op.operation_id}
                    </p>
                  </div>
                  <div className='flex shrink-0 items-center gap-1'>
                    {op.requires_auth ? (
                      <Badge variant='outline' className='text-[10px]'>
                        需鉴权
                      </Badge>
                    ) : null}
                    {op.is_write ? (
                      <Badge variant='outline' className='text-[10px] text-amber-600'>
                        写操作
                      </Badge>
                    ) : null}
                  </div>
                </div>
              ))
            )}
          </CardContent>
        </Card>

        <Card>
          <CardHeader className='flex-row items-center justify-between gap-2 pb-3'>
            <CardTitle className='flex items-center gap-2 text-sm'>
              <ShieldCheck className='size-4' />
              OpenAPI 合规审计
            </CardTitle>
            <Button
              size='sm'
              disabled={auditMut.isPending || project.operations.length === 0}
              onClick={() => auditMut.mutate()}
            >
              {auditMut.isPending ? '审计中...' : '一键体检'}
            </Button>
          </CardHeader>
          <CardContent className='space-y-3 text-xs'>
            {!comp ? (
              <p className='py-6 text-center text-muted-foreground'>
                点击「一键体检」，结合规则引擎与 BYO-LLM 审查文档完整度与错误码规范。
              </p>
            ) : (
              <>
                <div className='flex items-center justify-between rounded-md border bg-muted/40 p-3'>
                  <div>
                    <div className='text-muted-foreground'>契约健康分</div>
                    <div className='text-2xl font-bold'>{comp.score} 分</div>
                  </div>
                  <div className='text-right text-muted-foreground'>
                    <div>通过 {comp.passed_checks}/{comp.total_checks} 项</div>
                    <div>待改进 {comp.issues.length} 项</div>
                  </div>
                </div>
                {comp.llm_notes ? (
                  <div className='rounded-md border bg-muted/20 p-3 text-xs'>
                    <Label className='mb-1.5 block text-xs'>AI 架构建议</Label>
                    <div className='prose prose-sm dark:prose-invert max-w-none text-xs'>
                      <ReactMarkdown remarkPlugins={[remarkGfm]}>
                        {comp.llm_notes}
                      </ReactMarkdown>
                    </div>
                  </div>
                ) : null}
                <div className='max-h-[260px] space-y-1.5 overflow-y-auto'>
                  {comp.issues.map((issue, idx) => (
                    <div
                      key={`${issue.operation_id}-${issue.rule}-${idx}`}
                      className='rounded border px-2.5 py-1.5 text-[11px]'
                    >
                      <div className='flex items-center gap-1.5 font-medium'>
                        <Badge
                          variant={
                            issue.severity === 'error'
                              ? 'destructive'
                              : 'outline'
                          }
                          className='text-[10px]'
                        >
                          {issue.severity}
                        </Badge>
                        <span className='font-mono'>{issue.target}</span>
                      </div>
                      <p className='mt-0.5 text-muted-foreground'>
                        {issue.message}
                      </p>
                    </div>
                  ))}
                </div>
              </>
            )}
          </CardContent>
        </Card>
      </div>
    </div>
  )
}
