import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Puzzle, Trash2, Upload } from 'lucide-react'
import { toast } from 'sonner'
import { api } from '@/lib/jagent'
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
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from '@/components/ui/table'

export function Skills() {
  const queryClient = useQueryClient()
  const query = useQuery({ queryKey: ['skills'], queryFn: () => api.listSkills() })
  const [open, setOpen] = useState(false)
  const [repo, setRepo] = useState('')
  const [skill, setSkill] = useState('')
  const [error, setError] = useState<string | null>(null)

  const rows = query.data?.skills ?? []

  const install = useMutation({
    mutationFn: () => api.addSkill(repo.trim(), skill.trim()),
    onSuccess: (result) => {
      toast.success(`已安装 ${result.skill.name}；下一轮对话生效`)
      setOpen(false)
      setRepo('')
      setSkill('')
      void queryClient.invalidateQueries({ queryKey: ['skills'] })
    },
    onError: (error) => setError(String(error)),
  })

  const remove = useMutation({
    mutationFn: (name: string) => api.removeSkill(name),
    onSuccess: () => {
      toast.success('已移除；下一轮对话生效')
      void queryClient.invalidateQueries({ queryKey: ['skills'] })
    },
    onError: (error) => toast.error(String(error)),
  })

  return (
    <>
      <AppHeader />
      <Main fluid className='flex flex-1 flex-col gap-6'>
        <PageHeader
          title='技能'
          description='技能包会进入 planner 的工具选择面；安装/移除都在下一轮对话生效，无需重启。'
          actions={
            <Button onClick={() => setOpen(true)}>
              <Upload className='size-4' />
              安装技能
            </Button>
          }
        />

        {query.error ? (
          <ErrorState message={String(query.error)} onRetry={() => void query.refetch()} />
        ) : query.isPending ? (
          <p className='text-sm text-muted-foreground'>读取中…</p>
        ) : rows.length === 0 ? (
          <EmptyState
            title='还没有技能'
            description='从 GitHub 仓库安装一个技能包，例如 vercel-labs/skills 的 find-skills。'
            icon={Puzzle}
            action={
              <Button size='sm' onClick={() => setOpen(true)}>
                安装技能
              </Button>
            }
          />
        ) : (
          <div className='overflow-hidden rounded-xl border'>
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>技能</TableHead>
                  <TableHead>说明</TableHead>
                  <TableHead>状态</TableHead>
                  <TableHead className='w-20 text-right'>操作</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {rows.map((row) => (
                  <TableRow key={row.name}>
                    <TableCell className='font-mono text-xs'>{row.name}</TableCell>
                    <TableCell className='max-w-[640px] text-sm text-muted-foreground'>
                      {row.description || row.reason || '—'}
                    </TableCell>
                    <TableCell>
                      <StatusBadge status={row.status} />
                    </TableCell>
                    <TableCell>
                      <div className='flex justify-end'>
                        <Button
                          variant='ghost'
                          size='icon'
                          className='text-destructive'
                          onClick={() => {
                            if (window.confirm(`移除技能 ${row.name}？`)) {
                              remove.mutate(row.name)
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
        <DialogContent>
          <DialogHeader>
            <DialogTitle>安装技能</DialogTitle>
            <DialogDescription>
              从 GitHub 仓库的 skills/&lt;skill&gt; 目录安装。安装是同步的，可能需要一会儿。
            </DialogDescription>
          </DialogHeader>
          <div className='grid gap-3 py-2'>
            <div className='space-y-1.5'>
              <Label className='text-xs'>仓库</Label>
              <Input
                value={repo}
                placeholder='vercel-labs/skills'
                onChange={(event) => setRepo(event.target.value)}
              />
            </div>
            <div className='space-y-1.5'>
              <Label className='text-xs'>技能名</Label>
              <Input
                value={skill}
                placeholder='find-skills'
                onChange={(event) => setSkill(event.target.value)}
              />
            </div>
            {error ? <p className='text-sm text-destructive'>{error}</p> : null}
          </div>
          <DialogFooter>
            <Button variant='outline' onClick={() => setOpen(false)}>
              取消
            </Button>
            <Button
              onClick={() => {
                setError(null)
                install.mutate()
              }}
              disabled={install.isPending || !repo.trim() || !skill.trim()}
            >
              {install.isPending ? '安装中…' : '安装'}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </>
  )
}
