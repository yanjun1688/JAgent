import { useState } from 'react'
import { useNavigate } from '@tanstack/react-router'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { toast } from 'sonner'
import { Play, Plus, Puzzle, Trash2 } from 'lucide-react'
import { api } from '@/lib/jagent'
import { useDeveloperMode } from '@/context/developer-mode-provider'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card'
import { Input } from '@/components/ui/input'
import { Switch } from '@/components/ui/switch'
import { Textarea } from '@/components/ui/textarea'

export function SkillsTab() {
  const { devMode } = useDeveloperMode()
  const navigate = useNavigate()
  const queryClient = useQueryClient()
  const [showAdd, setShowAdd] = useState(false)
  const [name, setName] = useState('')
  const [description, setDescription] = useState('')
  const [triggers, setTriggers] = useState('')
  const [instructions, setInstructions] = useState('')
  const [caps, setCaps] = useState('')
  const [promptTemplate, setPromptTemplate] = useState('')

  const skillsQuery = useQuery({
    queryKey: ['skills', 'default'],
    queryFn: () => api.listSkills('default'),
  })

  const refreshSkills = () => {
    void queryClient.invalidateQueries({ queryKey: ['skills'] })
  }

  const createMutation = useMutation({
    mutationFn: () =>
      api.createSkill({
        name: name.trim(),
        description: description.trim() || name.trim(),
        triggers: triggers
          .split(/[,，\s]+/)
          .map((t) => t.trim())
          .filter(Boolean),
        instructions: instructions.trim(),
        recommended_capabilities: caps
          .split(/[,，\s]+/)
          .map((c) => c.trim())
          .filter(Boolean),
        prompt_template: promptTemplate.trim(),
      }),
    onSuccess: () => {
      setName('')
      setDescription('')
      setTriggers('')
      setInstructions('')
      setCaps('')
      setPromptTemplate('')
      setShowAdd(false)
      refreshSkills()
      toast.success('已创建可复用技能')
    },
    onError: (err) => toast.error(String(err)),
  })

  const toggleMutation = useMutation({
    mutationFn: ({ id, enabled }: { id: string; enabled: boolean }) =>
      api.updateSkill(id, { user_id: 'default', enabled }),
    onSuccess: () => {
      refreshSkills()
    },
    onError: (err) => toast.error(String(err)),
  })

  const deleteMutation = useMutation({
    mutationFn: (id: string) => api.deleteSkill(id, 'default'),
    onSuccess: () => {
      refreshSkills()
      toast.success('已删除自定义技能')
    },
    onError: (err) => toast.error(String(err)),
  })

  const openInWorkbench = (template: string, desc: string) => {
    const text = template || desc
    try {
      window.sessionStorage.setItem('jagent_prefill_prompt', text)
    } catch {
      // ignore storage errors
    }
    toast.success('已带入技能模板到工作台，补充参数后即可发送')
    void navigate({ to: '/' })
  }

  const items = skillsQuery.data?.items ?? []

  return (
    <div className='space-y-4'>
      <Card>
        <CardContent className='flex flex-wrap items-center justify-between gap-3 pt-4 text-xs'>
          <p className='text-muted-foreground'>
            命中触发词时，系统会自动把技能 SOP 注入规划器并提权所需能力；也可以点击卡片直接带入工作台使用。
          </p>
          <Button size='sm' onClick={() => setShowAdd((v) => !v)}>
            <Plus className='size-3.5' />
            新建技能
          </Button>
        </CardContent>
      </Card>

      {showAdd && (
        <Card>
          <CardHeader className='pb-2'>
            <CardTitle className='text-sm'>创建自定义技能 SOP</CardTitle>
          </CardHeader>
          <CardContent className='space-y-3 text-xs'>
            <div className='grid gap-2 sm:grid-cols-2'>
              <Input
                placeholder='技能名称（例如：周报汇总）'
                value={name}
                onChange={(e) => setName(e.target.value)}
              />
              <Input
                placeholder='触发词（空格或逗号分隔，如：周报 汇总）'
                value={triggers}
                onChange={(e) => setTriggers(e.target.value)}
              />
            </div>
            <Input
              placeholder='一句话简介'
              value={description}
              onChange={(e) => setDescription(e.target.value)}
            />
            <Textarea
              rows={3}
              placeholder='SOP 执行步骤（例如：1. 读取本周日志；2. 用 code_runner 统计；3. 输出 Markdown 周报）'
              value={instructions}
              onChange={(e) => setInstructions(e.target.value)}
            />
            <div className='grid gap-2 sm:grid-cols-2'>
              <Input
                placeholder='推荐能力名（可选，如：explore code_runner fs_write）'
                value={caps}
                onChange={(e) => setCaps(e.target.value)}
              />
              <Input
                placeholder='快捷启动提示词模板（可选）'
                value={promptTemplate}
                onChange={(e) => setPromptTemplate(e.target.value)}
              />
            </div>
            <div className='flex gap-2'>
              <Button
                size='sm'
                disabled={
                  !name.trim() ||
                  !instructions.trim() ||
                  createMutation.isPending
                }
                onClick={() => createMutation.mutate()}
              >
                保存技能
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

      <div className='grid gap-4 md:grid-cols-2'>
        {items.map((skill) => (
          <Card key={skill.id} className='flex flex-col'>
            <CardHeader className='flex-row items-start justify-between gap-2 pb-2'>
              <div className='min-w-0 space-y-1'>
                <div className='flex flex-wrap items-center gap-1.5'>
                  <Puzzle className='size-4 shrink-0 text-primary' />
                  <CardTitle className='text-sm'>{skill.name}</CardTitle>
                  <Badge variant={skill.builtin ? 'secondary' : 'outline'}>
                    {skill.builtin ? '内置 SOP' : '自定义'}
                  </Badge>
                  {devMode ? (
                    <span className='font-mono text-[10px] text-muted-foreground'>
                      {skill.id}
                    </span>
                  ) : null}
                </div>
                <p className='text-xs text-muted-foreground'>
                  {skill.description}
                </p>
              </div>
              <Switch
                checked={skill.enabled}
                disabled={toggleMutation.isPending}
                onCheckedChange={(v) =>
                  toggleMutation.mutate({ id: skill.id, enabled: v })
                }
              />
            </CardHeader>
            <CardContent className='flex flex-1 flex-col justify-between gap-3 text-xs'>
              <div className='space-y-2'>
                {skill.triggers.length > 0 && (
                  <div className='flex flex-wrap items-center gap-1'>
                    <span className='text-[11px] text-muted-foreground'>
                      触发词：
                    </span>
                    {skill.triggers.map((t) => (
                      <Badge
                        key={t}
                        variant='outline'
                        className='text-[10px] text-muted-foreground'
                      >
                        {t}
                      </Badge>
                    ))}
                  </div>
                )}
                <details className='rounded border bg-muted/20 p-2'>
                  <summary className='cursor-pointer text-[11px] font-medium text-muted-foreground'>
                    查看 SOP 执行步骤
                  </summary>
                  <pre className='mt-1.5 font-sans text-[11px] leading-5 whitespace-pre-wrap'>
                    {skill.instructions}
                  </pre>
                </details>
              </div>

              <div className='flex items-center justify-between gap-2 pt-1'>
                <Button
                  size='sm'
                  className='h-8 gap-1.5 text-xs'
                  onClick={() =>
                    openInWorkbench(skill.prompt_template, skill.description)
                  }
                >
                  <Play className='size-3.5' />
                  在工作台使用
                </Button>
                {!skill.builtin && (
                  <Button
                    size='sm'
                    variant='ghost'
                    className='h-8 text-xs text-destructive'
                    disabled={deleteMutation.isPending}
                    onClick={() => deleteMutation.mutate(skill.id)}
                  >
                    <Trash2 className='size-3.5' />
                    删除
                  </Button>
                )}
              </div>
            </CardContent>
          </Card>
        ))}
      </div>
    </div>
  )
}
