import { useEffect, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { BookOpen, Search } from 'lucide-react'
import { api } from '@/lib/jagent'
import { AppHeader } from '@/components/layout/app-header'
import { Main } from '@/components/layout/main'
import { PageHeader } from '@/components/page-header'
import { EmptyState } from '@/components/empty-state'
import { ErrorState } from '@/components/error-state'
import { Button } from '@/components/ui/button'
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from '@/components/ui/card'
import { Input } from '@/components/ui/input'
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select'

export function Knowledge() {
  const environments = useQuery({
    queryKey: ['environments'],
    queryFn: () => api.listEnvironments(),
    staleTime: 30_000,
  })
  const [envId, setEnvId] = useState('')
  const [chapter, setChapter] = useState('')
  const [runId, setRunId] = useState('')
  const [coverageRun, setCoverageRun] = useState('')

  useEffect(() => {
    if (!envId && environments.data?.active) setEnvId(environments.data.active)
  }, [envId, environments.data?.active])

  const page = useQuery({
    queryKey: ['knowledge', envId],
    queryFn: () => api.knowledgePage(envId),
    enabled: Boolean(envId),
    retry: false,
  })
  const content = useQuery({
    queryKey: ['knowledge-chapter', envId, chapter],
    queryFn: () => api.knowledgeChapter(envId, chapter),
    enabled: Boolean(envId && chapter),
    retry: false,
  })
  const coverage = useQuery({
    queryKey: ['coverage', envId, coverageRun],
    queryFn: () => api.knowledgeCoverage(coverageRun, envId),
    enabled: Boolean(envId && coverageRun),
    retry: false,
  })

  const envs = environments.data?.environments ?? []

  return (
    <>
      <AppHeader />
      <Main fluid className='flex flex-1 flex-col gap-6'>
        <PageHeader
          title='知识档案'
          description='每个环境一本书：索引 + 章节。覆盖差集表示「已知路径中本次未触及」，不是资产全集。'
        />

        <div className='flex flex-wrap items-center gap-2'>
          <Select value={envId} onValueChange={(value) => setEnvId(value)}>
            <SelectTrigger className='w-64'>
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
          <div className='flex items-center gap-2'>
            <Input
              className='w-64 font-mono text-xs'
              value={runId}
              placeholder='run_...（算覆盖差集）'
              onChange={(event) => setRunId(event.target.value)}
            />
            <Button
              variant='outline'
              size='sm'
              onClick={() => setCoverageRun(runId.trim())}
              disabled={!runId.trim()}
            >
              <Search className='size-4' />
              覆盖
            </Button>
          </div>
        </div>

        {!envId ? (
          <EmptyState title='先选择一个环境' icon={BookOpen} />
        ) : page.error ? (
          <ErrorState message={String(page.error)} onRetry={() => void page.refetch()} />
        ) : page.isPending ? (
          <p className='text-sm text-muted-foreground'>读取中…</p>
        ) : !page.data?.index ? (
          <EmptyState
            title='这个环境还没有知识档案'
            description='知识档案由运行投影物化；跑一次任务后回来看看。'
            icon={BookOpen}
          />
        ) : (
          <div className='grid gap-4 xl:grid-cols-[minmax(0,1fr)_320px]'>
            <div className='space-y-4'>
              <Card>
                <CardHeader>
                  <CardTitle className='text-base'>索引</CardTitle>
                  <CardDescription>已知路径与章节入口。</CardDescription>
                </CardHeader>
                <CardContent>
                  <pre className='max-h-[420px] overflow-auto rounded-md border bg-muted/30 p-3 text-xs whitespace-pre-wrap'>
                    {page.data.index}
                  </pre>
                </CardContent>
              </Card>

              {chapter ? (
                <Card>
                  <CardHeader>
                    <CardTitle className='font-mono text-base'>{chapter}</CardTitle>
                    <CardDescription>{content.data?.file ?? ''}</CardDescription>
                  </CardHeader>
                  <CardContent>
                    {content.error ? (
                      <ErrorState message={String(content.error)} />
                    ) : content.isPending ? (
                      <p className='text-sm text-muted-foreground'>读取中…</p>
                    ) : (
                      <pre className='max-h-[520px] overflow-auto rounded-md border bg-muted/30 p-3 text-xs whitespace-pre-wrap'>
                        {content.data?.content ?? ''}
                      </pre>
                    )}
                  </CardContent>
                </Card>
              ) : null}
            </div>

            <div className='space-y-4'>
              <Card>
                <CardHeader>
                  <CardTitle className='text-base'>章节</CardTitle>
                  <CardDescription>{page.data.chapters.length} 个</CardDescription>
                </CardHeader>
                <CardContent className='space-y-1'>
                  {page.data.chapters.length === 0 ? (
                    <p className='text-sm text-muted-foreground'>还没有章节。</p>
                  ) : (
                    page.data.chapters.map((name) => (
                      <button
                        key={name}
                        type='button'
                        onClick={() => setChapter(name)}
                        className={
                          chapter === name
                            ? 'w-full rounded-md bg-muted px-2 py-1.5 text-start font-mono text-xs'
                            : 'w-full rounded-md px-2 py-1.5 text-start font-mono text-xs hover:bg-muted'
                        }
                      >
                        {name}
                      </button>
                    ))
                  )}
                </CardContent>
              </Card>

              {coverageRun ? (
                <Card>
                  <CardHeader>
                    <CardTitle className='text-base'>覆盖差集</CardTitle>
                    <CardDescription className='font-mono text-xs'>{coverageRun}</CardDescription>
                  </CardHeader>
                  <CardContent className='space-y-3 text-xs'>
                    {coverage.error ? (
                      <ErrorState message={String(coverage.error)} />
                    ) : coverage.isPending ? (
                      <p className='text-muted-foreground'>计算中…</p>
                    ) : (
                      <>
                        <CoverageList label='已知' items={coverage.data?.known ?? []} />
                        <CoverageList label='本次触及' items={coverage.data?.touched ?? []} />
                        <CoverageList
                          label='未探索'
                          items={coverage.data?.unexplored ?? []}
                          tone='warn'
                        />
                      </>
                    )}
                  </CardContent>
                </Card>
              ) : null}
            </div>
          </div>
        )}
      </Main>
    </>
  )
}

function CoverageList({
  label,
  items,
  tone,
}: {
  label: string
  items: string[]
  tone?: 'warn'
}) {
  return (
    <div>
      <p className='mb-1 font-medium'>
        {label} <span className='text-muted-foreground'>({items.length})</span>
      </p>
      {items.length === 0 ? (
        <p className='text-muted-foreground'>—</p>
      ) : (
        <ul className='space-y-0.5'>
          {items.slice(0, 30).map((item) => (
            <li
              key={item}
              className={tone === 'warn' ? 'font-mono text-amber-700 dark:text-amber-300' : 'font-mono text-muted-foreground'}
            >
              {item}
            </li>
          ))}
        </ul>
      )}
    </div>
  )
}
