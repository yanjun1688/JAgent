import { useMemo, useState } from 'react'
import { Link } from '@tanstack/react-router'
import { useQuery } from '@tanstack/react-query'
import { ListFilter, PlayCircle, RefreshCw } from 'lucide-react'
import { api } from '@/lib/jagent'
import { statusLabel } from '@/lib/format'
import { AppHeader } from '@/components/layout/app-header'
import { Main } from '@/components/layout/main'
import { PageHeader } from '@/components/page-header'
import { StatusBadge } from '@/components/status-badge'
import { EmptyState } from '@/components/empty-state'
import { ErrorState } from '@/components/error-state'
import { Button } from '@/components/ui/button'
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

const STATUSES = ['all', 'completed', 'failed', 'running', 'waiting_human', 'cancelled']

export function Runs() {
  const [status, setStatus] = useState('all')
  const query = useQuery({
    queryKey: ['runs', 50],
    queryFn: () => api.listRuns(50),
    refetchInterval: 5000,
  })

  const rows = useMemo(() => {
    const all = query.data?.runs ?? []
    return status === 'all' ? all : all.filter((row) => row.status === status)
  }, [query.data, status])

  return (
    <>
      <AppHeader />
      <Main fluid className='flex flex-1 flex-col gap-6'>
        <PageHeader
          title='运行'
          description='每一次执行的记录。点开看结论、证据与过程；运行中可取消，等待确认时可批准。'
          actions={
            <Button variant='outline' onClick={() => void query.refetch()}>
              <RefreshCw className='size-4' />
              刷新
            </Button>
          }
        />

        <div className='flex items-center gap-2'>
          <ListFilter className='size-4 text-muted-foreground' />
          <Select value={status} onValueChange={setStatus}>
            <SelectTrigger className='h-8 w-44'>
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              {STATUSES.map((value) => (
                <SelectItem key={value} value={value}>
                  {value === 'all' ? '全部状态' : statusLabel(value)}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
          <span className='text-xs text-muted-foreground'>{rows.length} 条</span>
        </div>

        {query.error ? (
          <ErrorState message={String(query.error)} onRetry={() => void query.refetch()} />
        ) : query.isPending ? (
          <p className='text-sm text-muted-foreground'>读取中…</p>
        ) : rows.length === 0 ? (
          <EmptyState
            title={status === 'all' ? '还没有运行' : '这个状态下没有运行'}
            description='新建一个任务，执行结果会出现在这里。'
            icon={PlayCircle}
            action={
              status === 'all' ? (
                <Button asChild size='sm'>
                  <Link to='/tasks/create'>新建任务</Link>
                </Button>
              ) : undefined
            }
          />
        ) : (
          <div className='overflow-hidden rounded-xl border'>
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>运行</TableHead>
                  <TableHead>状态</TableHead>
                  <TableHead>摘要</TableHead>
                  <TableHead className='text-right'>最后事件</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {rows.map((row) => (
                  <TableRow key={row.run_id}>
                    <TableCell className='font-mono text-xs'>
                      <Link
                        to='/runs/$runId'
                        params={{ runId: row.run_id }}
                        className='hover:underline'
                      >
                        {row.run_id}
                      </Link>
                    </TableCell>
                    <TableCell>
                      <StatusBadge status={row.status} />
                    </TableCell>
                    <TableCell className='max-w-[520px] truncate text-sm text-muted-foreground'>
                      {row.summary || '—'}
                    </TableCell>
                    <TableCell className='text-right font-mono text-xs text-muted-foreground'>
                      #{row.updated_seq}
                    </TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          </div>
        )}
      </Main>
    </>
  )
}
