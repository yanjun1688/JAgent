import { useState } from 'react'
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

export function Knowledge() {
  // 能力清单是全局的（一章 = 一个 Provider），不按环境分书；env_id 只是标签。
  const envId = 'capabilities'
  const [chapter, setChapter] = useState('')
  const [runId, setRunId] = useState('')
  const [coverageRun, setCoverageRun] = useState('')

  const page = useQuery({
    queryKey: ['knowledge'],
    queryFn: () => api.knowledgePage(envId),
    retry: false,
  })
  const content = useQuery({
    queryKey: ['knowledge-chapter', chapter],
    queryFn: () => api.knowledgeChapter(envId, chapter),
    enabled: Boolean(chapter),
    retry: false,
  })
  const coverage = useQuery({
    queryKey: ['coverage', coverageRun],
    queryFn: () => api.knowledgeCoverage(coverageRun, envId),
    enabled: Boolean(coverageRun),
    retry: false,
  })

  return (
    <>
      <AppHeader />
      <Main fluid className='flex flex-1 flex-col gap-6'>
        <PageHeader
          title='能力清单'
          description='一章 = 一个能力来源（内置工具 / 某个 MCP 服务 / 外置目录）。这是 Agent 现在会什么，不是关于被测系统的知识。'
        />

        <div className='flex flex-wrap items-center gap-2'>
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

        {page.error ? (
          <ErrorState message={String(page.error)} onRetry={() => void page.refetch()} />
        ) : page.isPending ? (
          <p className='text-sm text-muted-foreground'>读取中…</p>
        ) : !page.data?.index ? (
          <EmptyState
            title='还没有加载任何能力'
            description='先配置一个 MCP 服务，或使用内置工具；能力清单会立刻出现。'
            icon={BookOpen}
          />
        ) : (
          <div className='grid gap-4 xl:grid-cols-[minmax(0,1fr)_320px]'>
            <div className='space-y-4'>
              <Card>
                <CardHeader>
                  <CardTitle className='text-base'>概览</CardTitle>
                  <CardDescription>一共会多少能力、分布在哪些来源。</CardDescription>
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
                    <CardTitle className='text-base'>覆盖情况</CardTitle>
                    <CardDescription className='font-mono text-xs'>{coverageRun}</CardDescription>
                  </CardHeader>
                  <CardContent className='space-y-3 text-xs'>
                    {coverage.error ? (
                      <ErrorState message={String(coverage.error)} />
                    ) : coverage.isPending ? (
                      <p className='text-muted-foreground'>计算中…</p>
                    ) : (
                      <>
                        <CoverageList label='已知能力' items={coverage.data?.known ?? []} />
                        <CoverageList label='本次运行用到' items={coverage.data?.touched ?? []} />
                        <CoverageList
                          label='从未用过'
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
