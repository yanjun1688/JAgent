import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Plus, Trash2 } from 'lucide-react'
import { toast } from 'sonner'
import { api, friendlyErrorMessage } from '@/lib/jagent'
import { Button } from '@/components/ui/button'
import { Card, CardContent } from '@/components/ui/card'
import { Input } from '@/components/ui/input'
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select'
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs'
import { AppHeader } from '@/components/layout/app-header'
import { Main } from '@/components/layout/main'
import { PageHeader } from '@/components/page-header'
import { UsageGuideCard } from '@/components/usage-guide-card'
import { CaseStudioTab } from './case-studio-tab'
import { LlmProvidersTab } from './llm-providers-tab'
import { RunnerTab } from './runner-tab'
import { SpecComplianceTab } from './spec-compliance-tab'

export function ApiStudioPage() {
  const qc = useQueryClient()
  const [selectedId, setSelectedId] = useState('')
  const [showNewForm, setShowNewForm] = useState(false)
  const [newName, setNewName] = useState('')
  const [newBaseUrl, setNewBaseUrl] = useState('')
  const [tab, setTab] = useState('spec')

  const projectsQuery = useQuery({
    queryKey: ['studio-projects'],
    queryFn: () => api.listStudioProjects(),
  })

  const projects = projectsQuery.data?.projects ?? []
  const currentProject =
    projects.find((p) => p.id === selectedId) ?? projects[0] ?? null

  const createMut = useMutation({
    mutationFn: () =>
      api.createStudioProject({
        name: newName.trim(),
        base_url: newBaseUrl.trim(),
      }),
    onSuccess: (created) => {
      setSelectedId(created.id)
      setShowNewForm(false)
      setNewName('')
      setNewBaseUrl('')
      qc.invalidateQueries({ queryKey: ['studio-projects'] })
      toast.success(`已创建项目「${created.name}」`)
    },
    onError: (err) => toast.error(friendlyErrorMessage(err)),
  })

  const deleteMut = useMutation({
    mutationFn: (id: string) => api.deleteStudioProject(id),
    onSuccess: () => {
      setSelectedId('')
      qc.invalidateQueries({ queryKey: ['studio-projects'] })
      toast.success('已删除项目')
    },
    onError: (err) => toast.error(friendlyErrorMessage(err)),
  })

  return (
    <>
      <AppHeader />
      <Main fluid className='space-y-4'>
        <PageHeader
          title='API 质量与发版验真'
          description='BYO-LLM 模型中心、OpenAPI 规范审计、四类用例生成与 PES 契约受控执行。'
          actions={
            <div className='flex flex-wrap items-center gap-2'>
              {projects.length > 0 && (
                <Select
                  value={currentProject?.id ?? ''}
                  onValueChange={setSelectedId}
                >
                  <SelectTrigger className='w-56'>
                    <SelectValue placeholder='选择验证项目' />
                  </SelectTrigger>
                  <SelectContent>
                    {projects.map((p) => (
                      <SelectItem key={p.id} value={p.id}>
                        {p.name} ({p.operations.length} 接口)
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
              )}
              <Button
                size='sm'
                variant='outline'
                onClick={() => setShowNewForm((v) => !v)}
              >
                <Plus className='mr-1 h-4 w-4' />
                新建项目
              </Button>
              {currentProject && (
                <Button
                  size='sm'
                  variant='ghost'
                  onClick={() => {
                    if (
                      window.confirm(
                        `确认删除项目「${currentProject.name}」吗？`
                      )
                    ) {
                      deleteMut.mutate(currentProject.id)
                    }
                  }}
                  disabled={deleteMut.isPending}
                >
                  <Trash2 className='h-4 w-4 text-red-500' />
                </Button>
              )}
            </div>
          }
        />

        <UsageGuideCard
          title='如何使用 API 验真'
          steps={[
            '选择或新建测试项目，导入 OpenAPI 契约（支持粘贴、URL 拉取或本地文件）并运行合规审计。',
            '在“用例工坊”一键生成 4 维接口用例与端到端业务链路用例，支持手动增删改。',
            '在“受控执行”中发起测试运行，写操作默认触发人工审批门禁；失败步骤支持 AI 根因诊断与单步分叉重跑。',
          ]}
          defaultOpen={false}
        />

        {showNewForm && (
          <Card>
            <CardContent className='flex flex-wrap items-center gap-2 pt-4'>
              <Input
                className='w-56'
                placeholder='项目名称（如 JAgent Store）'
                value={newName}
                onChange={(e) => setNewName(e.target.value)}
              />
              <Input
                className='w-80'
                placeholder='默认 Base URL（如 http://127.0.0.1:8100）'
                value={newBaseUrl}
                onChange={(e) => setNewBaseUrl(e.target.value)}
              />
              <Button
                size='sm'
                onClick={() => createMut.mutate()}
                disabled={!newName.trim() || createMut.isPending}
              >
                {createMut.isPending ? '创建中...' : '确认创建'}
              </Button>
              <Button
                size='sm'
                variant='ghost'
                onClick={() => setShowNewForm(false)}
              >
                取消
              </Button>
            </CardContent>
          </Card>
        )}

        <Tabs value={tab} onValueChange={setTab}>
          <TabsList>
            <TabsTrigger value='spec'>规范与合规</TabsTrigger>
            <TabsTrigger value='cases'>AI 用例工坊</TabsTrigger>
            <TabsTrigger value='runner'>契约执行与验真</TabsTrigger>
            <TabsTrigger value='llm'>BYO-LLM 模型中心</TabsTrigger>
          </TabsList>

          <TabsContent value='spec' className='mt-4'>
            {currentProject ? (
              <SpecComplianceTab project={currentProject} />
            ) : (
              <Card>
                <CardContent className='text-muted-foreground py-8 text-center text-sm'>
                  请先点击右上角「新建项目」，再导入 OpenAPI 规范进行合规审计。
                </CardContent>
              </Card>
            )}
          </TabsContent>

          <TabsContent value='cases' className='mt-4'>
            {currentProject ? (
              <CaseStudioTab project={currentProject} />
            ) : (
              <Card>
                <CardContent className='text-muted-foreground py-8 text-center text-sm'>
                  请先选择或创建一个验证项目。
                </CardContent>
              </Card>
            )}
          </TabsContent>

          <TabsContent value='runner' className='mt-4'>
            {currentProject ? (
              <RunnerTab project={currentProject} />
            ) : (
              <Card>
                <CardContent className='text-muted-foreground py-8 text-center text-sm'>
                  请先选择或创建一个验证项目。
                </CardContent>
              </Card>
            )}
          </TabsContent>

          <TabsContent value='llm' className='mt-4'>
            <LlmProvidersTab />
          </TabsContent>
        </Tabs>
      </Main>
    </>
  )
}
