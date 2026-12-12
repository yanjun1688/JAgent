import { useMemo, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { BookOpen, Search } from 'lucide-react'
import { api, type PlannerCapability } from '@/lib/jagent'
import { Button } from '@/components/ui/button'
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from '@/components/ui/card'
import { Input } from '@/components/ui/input'
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs'
import { EmptyState } from '@/components/empty-state'
import { ErrorState } from '@/components/error-state'
import { AppHeader } from '@/components/layout/app-header'
import { Main } from '@/components/layout/main'
import { PageHeader } from '@/components/page-header'

export function Knowledge() {
  // 能力清单是全局的（一章 = 一个 Provider），不按环境分书；env_id 只是标签。
  const envId = 'capabilities'
  const [mode, setMode] = useState('sources')
  const [chapter, setChapter] = useState('')
  const [runId, setRunId] = useState('')
  const [coverageRun, setCoverageRun] = useState('')

  const page = useQuery({
    queryKey: ['knowledge', envId],
    queryFn: () => api.knowledgePage(envId),
    retry: false,
  })
  const content = useQuery({
    queryKey: ['knowledge-chapter', envId, chapter],
    queryFn: () => api.knowledgeChapter(envId, chapter),
    enabled: Boolean(chapter),
    retry: false,
  })
  const coverage = useQuery({
    queryKey: ['coverage', envId, coverageRun],
    queryFn: () => api.knowledgeCoverage(coverageRun, envId),
    enabled: Boolean(coverageRun),
    retry: false,
  })
  // 模型视角只在切到该页签时读：它是同一份能力矩阵的另一个投影。
  const planner = useQuery({
    queryKey: ['planner-capabilities'],
    queryFn: () => api.plannerCapabilities(),
    enabled: mode === 'planner',
    retry: false,
  })
  const plannerChars = useMemo(
    () => JSON.stringify(planner.data?.capabilities ?? []).length,
    [planner.data]
  )

  return (
    <>
      <AppHeader />
      <Main fluid className='flex flex-1 flex-col gap-6'>
        <PageHeader
          title='能力清单'
          description='一章 = 一个能力来源（内置工具 / 某个 MCP 服务 / 外置目录）。这是 Agent 现在会什么，不是关于被测系统的知识。'
        />

        <Tabs value={mode} onValueChange={setMode} className='space-y-4'>
          <TabsList className='w-fit'>
            <TabsTrigger value='sources'>按来源</TabsTrigger>
            <TabsTrigger value='planner'>模型看到什么</TabsTrigger>
          </TabsList>

          <TabsContent value='planner' className='space-y-4'>
            {planner.error ? (
              <ErrorState
                message={String(planner.error)}
                onRetry={() => void planner.refetch()}
              />
            ) : planner.isPending ? (
              <p className='text-sm text-muted-foreground'>读取中…</p>
            ) : !planner.data?.capabilities.length ? (
              <EmptyState
                title='还没有能力'
                description='先配置一个 MCP 服务，或使用内置工具；模型视角会立刻出现。'
                icon={BookOpen}
              />
            ) : (
              <>
                <p className='text-sm text-muted-foreground'>
                  Planning
                  只看到这四个字段：工具名、命令模板、鉴权一律不下发。共{' '}
                  <span className='font-mono'>{planner.data.count}</span>{' '}
                  个能力；能力矩阵 JSON 约{' '}
                  <span className='font-mono'>{plannerChars}</span>{' '}
                  字符（不含围栏与截断）。
                </p>
                <p className='text-xs text-muted-foreground'>
                  运行时从真实调用学到的结构只作为提示词小节，不是合同，不在这里；这里只有能力矩阵的投影。
                </p>
                <div className='grid gap-3 xl:grid-cols-2'>
                  {planner.data.capabilities.map((capability) => (
                    <PlannerCard
                      key={capability.name}
                      capability={capability}
                    />
                  ))}
                </div>
              </>
            )}
          </TabsContent>

          <TabsContent value='sources' className='space-y-4'>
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
              <ErrorState
                message={String(page.error)}
                onRetry={() => void page.refetch()}
              />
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
                      <CardDescription>
                        一共会多少能力、分布在哪些来源。
                      </CardDescription>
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
                        <CardTitle className='font-mono text-base'>
                          {chapter}
                        </CardTitle>
                        <CardDescription>
                          {content.data?.file ?? ''}
                        </CardDescription>
                      </CardHeader>
                      <CardContent>
                        {content.error ? (
                          <ErrorState message={String(content.error)} />
                        ) : content.isPending ? (
                          <p className='text-sm text-muted-foreground'>
                            读取中…
                          </p>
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
                      <CardDescription>
                        {page.data.chapters.length} 个
                      </CardDescription>
                    </CardHeader>
                    <CardContent className='space-y-1'>
                      {page.data.chapters.length === 0 ? (
                        <p className='text-sm text-muted-foreground'>
                          还没有章节。
                        </p>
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
                        <CardDescription className='font-mono text-xs'>
                          {coverageRun}
                        </CardDescription>
                      </CardHeader>
                      <CardContent className='space-y-3 text-xs'>
                        {coverage.error ? (
                          <ErrorState message={String(coverage.error)} />
                        ) : coverage.isPending ? (
                          <p className='text-muted-foreground'>计算中…</p>
                        ) : (
                          <>
                            <CoverageList
                              label='已知能力'
                              items={coverage.data?.known ?? []}
                            />
                            <CoverageList
                              label='本次运行用到'
                              items={coverage.data?.touched ?? []}
                            />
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
          </TabsContent>
        </Tabs>
      </Main>
    </>
  )
}

/** 一张能力卡：模型看到的四个字段，schema 默认折叠。 */
function PlannerCard({ capability }: { capability: PlannerCapability }) {
  return (
    <Card>
      <CardHeader className='pb-2'>
        <CardTitle className='font-mono text-sm'>{capability.name}</CardTitle>
        <CardDescription>
          {capability.when_to_use || '（没写适用场景）'}
        </CardDescription>
      </CardHeader>
      <CardContent className='space-y-2'>
        <SchemaBlock
          label='入参 input_schema'
          schema={capability.input_schema}
        />
        <SchemaBlock
          label='出参 output_schema'
          schema={capability.output_schema}
        />
      </CardContent>
    </Card>
  )
}

function SchemaBlock({
  label,
  schema,
}: {
  label: string
  schema: Record<string, unknown>
}) {
  const [open, setOpen] = useState(false)
  const empty = !schema || Object.keys(schema).length === 0
  return (
    <details
      className='rounded-md border bg-muted/20 px-2 py-1.5'
      onToggle={(event) => setOpen(event.currentTarget.open)}
    >
      <summary className='cursor-pointer text-xs'>
        {label}
        <span className='ms-1 text-muted-foreground'>
          {empty ? '（没声明）' : ''}
        </span>
      </summary>
      {/* 展开才格式化：厂商 outputSchema 可能几十万字符，折叠时不该付这个代价。 */}
      {open ? (
        <pre className='mt-2 max-h-64 overflow-auto text-xs whitespace-pre-wrap'>
          {empty ? '—' : JSON.stringify(schema, null, 2)}
        </pre>
      ) : null}
    </details>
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
              className={
                tone === 'warn'
                  ? 'font-mono text-amber-700 dark:text-amber-300'
                  : 'font-mono text-muted-foreground'
              }
            >
              {item}
            </li>
          ))}
        </ul>
      )}
    </div>
  )
}
