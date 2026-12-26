import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { toast } from 'sonner'
import {
  Brain,
  Check,
  Pencil,
  Plus,
  Puzzle,
  Search,
  Sparkles,
  Trash2,
  X,
} from 'lucide-react'
import { api, type UserMemoryItem } from '@/lib/jagent'
import { useDeveloperMode } from '@/context/developer-mode-provider'
import { AppHeader } from '@/components/layout/app-header'
import { Main } from '@/components/layout/main'
import { PageHeader } from '@/components/page-header'
import { EmptyState } from '@/components/empty-state'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card'
import { Input } from '@/components/ui/input'
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select'
import { Switch } from '@/components/ui/switch'
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs'
import { Textarea } from '@/components/ui/textarea'

const SOURCE_ZH: Record<UserMemoryItem['source'], string> = {
  manual: '手动添加',
  explicit_chat: '对话记住',
  auto_extracted: '自动提炼',
}

export function Skills() {
  const { devMode } = useDeveloperMode()
  const queryClient = useQueryClient()
  const [tab, setTab] = useState<'memory' | 'skills'>('memory')
  const [q, setQ] = useState('')
  const [showAdd, setShowAdd] = useState(false)
  const [newContent, setNewContent] = useState('')
  const [newKind, setNewKind] = useState<'semantic' | 'episodic'>('semantic')
  const [newTags, setNewTags] = useState('')
  const [editingId, setEditingId] = useState<string | null>(null)
  const [editContent, setEditContent] = useState('')

  const memoryQuery = useQuery({
    queryKey: ['user-memory', 'default'],
    queryFn: () => api.listMemory('default', 'all'),
  })

  const refreshMemory = () => {
    void queryClient.invalidateQueries({ queryKey: ['user-memory'] })
  }

  const createMutation = useMutation({
    mutationFn: () =>
      api.createMemory({
        content: newContent.trim(),
        kind: newKind,
        tags: newTags
          .split(/[,，\s]+/)
          .map((t) => t.trim())
          .filter(Boolean),
        status: 'active',
      }),
    onSuccess: () => {
      setNewContent('')
      setNewTags('')
      setShowAdd(false)
      refreshMemory()
      toast.success('已保存长期记忆')
    },
    onError: (err) => toast.error(String(err)),
  })

  const updateMutation = useMutation({
    mutationFn: ({ id, content }: { id: string; content: string }) =>
      api.updateMemory(id, { content }),
    onSuccess: () => {
      setEditingId(null)
      refreshMemory()
      toast.success('已更新记忆')
    },
    onError: (err) => toast.error(String(err)),
  })

  const approveMutation = useMutation({
    mutationFn: (id: string) => api.approveMemory(id),
    onSuccess: () => {
      refreshMemory()
      toast.success('已批准记住，后续新对话将自动参考')
    },
    onError: (err) => toast.error(String(err)),
  })

  const dismissMutation = useMutation({
    mutationFn: (id: string) => api.dismissMemory(id),
    onSuccess: () => {
      refreshMemory()
      toast.success('已忽略该条建议')
    },
    onError: (err) => toast.error(String(err)),
  })

  const deleteMutation = useMutation({
    mutationFn: (id: string) => api.deleteMemory(id),
    onSuccess: () => {
      refreshMemory()
      toast.success('已删除记忆')
    },
    onError: (err) => toast.error(String(err)),
  })

  const settingsMutation = useMutation({
    mutationFn: (patch: { auto_extract?: boolean; auto_approve?: boolean }) =>
      api.updateMemorySettings({ user_id: 'default', ...patch }),
    onSuccess: () => {
      refreshMemory()
      toast.success('记忆设置已更新')
    },
    onError: (err) => toast.error(String(err)),
  })

  const allItems = memoryQuery.data?.items ?? []
  const pendingItems = allItems.filter((i) => i.status === 'pending')
  const activeItems = allItems.filter((i) => {
    if (i.status !== 'active') return false
    if (!q.trim()) return true
    const needle = q.trim().toLowerCase()
    return (
      i.content.toLowerCase().includes(needle) ||
      i.tags.some((t) => t.toLowerCase().includes(needle))
    )
  })
  const settings = memoryQuery.data?.settings ?? {
    auto_extract: true,
    auto_approve: false,
  }

  return (
    <>
      <AppHeader />
      <Main fluid className='flex flex-1 flex-col gap-4'>
        <PageHeader
          title='记忆与技能'
          description='跨会话长期记忆（混合模式：显式“记住” + 后台轻量提炼）与可复用技能 SOP。'
        />

        <Tabs
          value={tab}
          onValueChange={(v) => setTab(v as 'memory' | 'skills')}
          className='space-y-4'
        >
          <TabsList>
            <TabsTrigger value='memory' className='gap-1.5'>
              <Brain className='size-3.5' />
              长期记忆（{activeItems.length}）
              {pendingItems.length > 0 ? (
                <Badge variant='destructive' className='ml-1 h-4 px-1 text-[10px]'>
                  {pendingItems.length} 待确认
                </Badge>
              ) : null}
            </TabsTrigger>
            <TabsTrigger value='skills' className='gap-1.5'>
              <Puzzle className='size-3.5' />
              可复用技能（Wave 2）
            </TabsTrigger>
          </TabsList>

          {/* ======================== Tab 1: 跨会话长期记忆 ======================== */}
          <TabsContent value='memory' className='space-y-4'>
            <Card>
              <CardContent className='flex flex-wrap items-center justify-between gap-4 pt-4'>
                <div className='flex flex-wrap items-center gap-6 text-xs'>
                  <label className='flex items-center gap-2'>
                    <Switch
                      checked={settings.auto_extract}
                      disabled={settingsMutation.isPending}
                      onCheckedChange={(v) =>
                        settingsMutation.mutate({ auto_extract: v })
                      }
                    />
                    <span>对话后后台自动提炼</span>
                  </label>
                  <label className='flex items-center gap-2'>
                    <Switch
                      checked={settings.auto_approve}
                      disabled={
                        !settings.auto_extract || settingsMutation.isPending
                      }
                      onCheckedChange={(v) =>
                        settingsMutation.mutate({ auto_approve: v })
                      }
                    />
                    <span className='text-muted-foreground'>
                      自动生效（关闭则先出待确认建议）
                    </span>
                  </label>
                </div>
                <Button size='sm' onClick={() => setShowAdd((v) => !v)}>
                  <Plus className='size-3.5' />
                  新增记忆
                </Button>
              </CardContent>
            </Card>

            {showAdd && (
              <Card>
                <CardHeader className='pb-2'>
                  <CardTitle className='text-sm'>添加长期记忆</CardTitle>
                </CardHeader>
                <CardContent className='space-y-3 text-xs'>
                  <Textarea
                    rows={3}
                    placeholder='例如：我的 Apifox 主项目 ID 是 5928245；或：所有分析报告先给结论表格再给建议'
                    value={newContent}
                    onChange={(e) => setNewContent(e.target.value)}
                  />
                  <div className='flex flex-wrap items-center gap-2'>
                    <Select
                      value={newKind}
                      onValueChange={(v) =>
                        setNewKind(v as 'semantic' | 'episodic')
                      }
                    >
                      <SelectTrigger className='h-8 w-40 text-xs'>
                        <SelectValue />
                      </SelectTrigger>
                      <SelectContent>
                        <SelectItem value='semantic'>
                          偏好 / 项目事实 (semantic)
                        </SelectItem>
                        <SelectItem value='episodic'>
                          跨会话经验 (episodic)
                        </SelectItem>
                      </SelectContent>
                    </Select>
                    <Input
                      className='h-8 max-w-xs text-xs'
                      placeholder='标签（空格或逗号分隔，可选）'
                      value={newTags}
                      onChange={(e) => setNewTags(e.target.value)}
                    />
                    <Button
                      size='sm'
                      disabled={!newContent.trim() || createMutation.isPending}
                      onClick={() => createMutation.mutate()}
                    >
                      保存
                    </Button>
                    <Button
                      size='sm'
                      variant='ghost'
                      onClick={() => setShowAdd(false)}
                    >
                      取消
                    </Button>
                  </div>
                </CardContent>
              </Card>
            )}

            {pendingItems.length > 0 && (
              <Card className='border-amber-300 bg-amber-50/40 dark:border-amber-900 dark:bg-amber-950/20'>
                <CardHeader className='pb-2'>
                  <CardTitle className='flex items-center gap-1.5 text-sm'>
                    <Sparkles className='size-4 text-amber-600' />
                    AI 从历史对话提炼的待确认建议（{pendingItems.length}）
                  </CardTitle>
                </CardHeader>
                <CardContent className='space-y-2'>
                  {pendingItems.map((item) => (
                    <div
                      key={item.id}
                      className='flex flex-wrap items-center justify-between gap-2 rounded-md border bg-background p-3 text-xs'
                    >
                      <div className='min-w-0 flex-1 space-y-1'>
                        <div className='flex items-center gap-1.5'>
                          <Badge variant='outline' className='text-[10px]'>
                            {item.kind === 'semantic' ? '语义偏好' : '历史经验'}
                          </Badge>
                          {devMode ? (
                            <span className='font-mono text-[10px] text-muted-foreground'>
                              {item.id}
                            </span>
                          ) : null}
                        </div>
                        <p className='leading-5'>{item.content}</p>
                      </div>
                      <div className='flex items-center gap-1.5'>
                        <Button
                          size='sm'
                          className='h-7 gap-1 px-2.5 text-xs'
                          disabled={approveMutation.isPending}
                          onClick={() => approveMutation.mutate(item.id)}
                        >
                          <Check className='size-3.5' />
                          批准记住
                        </Button>
                        <Button
                          size='sm'
                          variant='ghost'
                          className='h-7 gap-1 px-2 text-xs text-muted-foreground'
                          disabled={dismissMutation.isPending}
                          onClick={() => dismissMutation.mutate(item.id)}
                        >
                          <X className='size-3.5' />
                          忽略
                        </Button>
                      </div>
                    </div>
                  ))}
                </CardContent>
              </Card>
            )}

            <Card>
              <CardHeader className='flex-row items-center justify-between gap-2 pb-3'>
                <CardTitle className='text-sm'>
                  已生效长期记忆（新对话自动参考）
                </CardTitle>
                <div className='relative w-64'>
                  <Search className='absolute top-2 left-2.5 size-3.5 text-muted-foreground' />
                  <Input
                    className='h-8 pl-8 text-xs'
                    placeholder='搜索记忆内容或标签…'
                    value={q}
                    onChange={(e) => setQ(e.target.value)}
                  />
                </div>
              </CardHeader>
              <CardContent className='space-y-2'>
                {activeItems.length === 0 ? (
                  <p className='py-6 text-center text-xs text-muted-foreground'>
                    暂无已生效的长期记忆。你可以点右上角「新增记忆」，或在工作台直接发送「记住：xxx」。
                  </p>
                ) : (
                  activeItems.map((item) => (
                    <div
                      key={item.id}
                      className='flex items-start justify-between gap-3 rounded-md border p-3 text-xs'
                    >
                      <div className='min-w-0 flex-1 space-y-1.5'>
                        <div className='flex flex-wrap items-center gap-1.5'>
                          <Badge variant='secondary' className='text-[10px]'>
                            {item.kind === 'semantic' ? '语义偏好' : '历史经验'}
                          </Badge>
                          <Badge variant='outline' className='text-[10px]'>
                            {SOURCE_ZH[item.source]}
                          </Badge>
                          {item.tags.map((tag) => (
                            <Badge
                              key={tag}
                              variant='outline'
                              className='text-[10px] text-muted-foreground'
                            >
                              #{tag}
                            </Badge>
                          ))}
                          {devMode ? (
                            <span className='font-mono text-[10px] text-muted-foreground'>
                              {item.id}
                            </span>
                          ) : null}
                        </div>

                        {editingId === item.id ? (
                          <div className='flex gap-2 pt-1'>
                            <Input
                              className='h-8 text-xs'
                              value={editContent}
                              onChange={(e) => setEditContent(e.target.value)}
                            />
                            <Button
                              size='sm'
                              className='h-8'
                              disabled={updateMutation.isPending}
                              onClick={() =>
                                updateMutation.mutate({
                                  id: item.id,
                                  content: editContent.trim(),
                                })
                              }
                            >
                              保存
                            </Button>
                            <Button
                              size='sm'
                              variant='ghost'
                              className='h-8'
                              onClick={() => setEditingId(null)}
                            >
                              取消
                            </Button>
                          </div>
                        ) : (
                          <p className='leading-5 whitespace-pre-wrap'>
                            {item.content}
                          </p>
                        )}
                      </div>

                      {editingId !== item.id && (
                        <div className='flex shrink-0 items-center gap-1'>
                          <Button
                            size='sm'
                            variant='ghost'
                            className='h-7 w-7 p-0'
                            title='编辑'
                            onClick={() => {
                              setEditingId(item.id)
                              setEditContent(item.content)
                            }}
                          >
                            <Pencil className='size-3.5' />
                          </Button>
                          <Button
                            size='sm'
                            variant='ghost'
                            className='h-7 w-7 p-0 text-destructive'
                            title='删除'
                            disabled={deleteMutation.isPending}
                            onClick={() => deleteMutation.mutate(item.id)}
                          >
                            <Trash2 className='size-3.5' />
                          </Button>
                        </div>
                      )}
                    </div>
                  ))
                )}
              </CardContent>
            </Card>
          </TabsContent>

          {/* ======================== Tab 2: 可复用技能 (Wave 2) ======================== */}
          <TabsContent value='skills'>
            <EmptyState
              title='可复用技能 SOP（Wave 2 即将启用）'
              description='长期记忆已率先上线。下一步将在此页补齐程序性技能包（如 Apifox 接口自动化测试、双股行情快报 SOP）与一键带入工作台执行。'
              icon={Puzzle}
            />
          </TabsContent>
        </Tabs>
      </Main>
    </>
  )
}
