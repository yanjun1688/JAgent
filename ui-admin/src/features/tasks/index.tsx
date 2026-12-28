import { Link } from '@tanstack/react-router'
import { useQuery } from '@tanstack/react-query'
import { ListTodo, Plus } from 'lucide-react'
import { api } from '@/lib/jagent'
import { formatTime } from '@/lib/format'
import { useDeveloperMode } from '@/context/developer-mode-context'
import { AppHeader } from '@/components/layout/app-header'
import { Main } from '@/components/layout/main'
import { PageHeader } from '@/components/page-header'
import { EmptyState } from '@/components/empty-state'
import { ErrorState } from '@/components/error-state'
import { Button } from '@/components/ui/button'
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from '@/components/ui/table'

export function Tasks() {
  const { devMode } = useDeveloperMode()
  const query = useQuery({
    queryKey: ['sessions'],
    queryFn: () => api.listSessions(),
    refetchInterval: 15000,
  })

  const sessions = query.data?.sessions ?? []

  return (
    <>
      <AppHeader />
      <Main fluid className='flex flex-1 flex-col gap-6'>
        <PageHeader
          title='任务'
          description='一次业务意图 = 一个任务；任务里可以有多轮对话和多次运行。'
          actions={
            <Button asChild>
              <Link to='/tasks/create'>
                <Plus className='size-4' />
                新建任务
              </Link>
            </Button>
          }
        />

        {query.error ? (
          <ErrorState message={String(query.error)} onRetry={() => void query.refetch()} />
        ) : query.isPending ? (
          <p className='text-sm text-muted-foreground'>读取中…</p>
        ) : sessions.length === 0 ? (
          <EmptyState
            title='还没有任务'
            description='说一句你要做的事，运行结果会挂在这个任务下。'
            icon={ListTodo}
            action={
              <Button asChild size='sm'>
                <Link to='/tasks/create'>新建任务</Link>
              </Button>
            }
          />
        ) : (
          <div className='overflow-hidden rounded-xl border'>
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>任务</TableHead>
                  <TableHead>轮次</TableHead>
                  <TableHead>运行</TableHead>
                  <TableHead>最近活动</TableHead>
                  <TableHead>最近 run</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {sessions.map((session) => (
                  <TableRow key={session.session_id}>
                    <TableCell>
                      <Link
                        to='/tasks/$sessionId'
                        params={{ sessionId: session.session_id }}
                        className='block max-w-[520px] truncate font-medium hover:underline'
                      >
                        {session.title || '未命名任务'}
                      </Link>
                      {devMode ? (
                        <span className='font-mono text-xs text-muted-foreground'>
                          {session.session_id}
                        </span>
                      ) : null}
                    </TableCell>
                    <TableCell className='font-mono text-xs'>{session.turns}</TableCell>
                    <TableCell className='font-mono text-xs'>{session.runs}</TableCell>
                    <TableCell className='text-xs text-muted-foreground'>
                      {formatTime(session.last_at)}
                    </TableCell>
                    <TableCell className='font-mono text-xs text-muted-foreground'>
                      {session.last_run_id ? (
                        <Link
                          to='/runs/$runId'
                          params={{ runId: session.last_run_id }}
                          className='hover:underline'
                        >
                          {devMode ? session.last_run_id : '查看详情'}
                        </Link>
                      ) : (
                        '—'
                      )}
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
