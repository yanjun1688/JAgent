import { useEffect, useRef, useState } from 'react'
import { useNavigate } from '@tanstack/react-router'
import {
  AlertTriangle,
  Code2,
  FileCode2,
  FolderOpen,
  Link2,
  Plus,
  Sparkles,
  Trash2,
  Upload,
} from 'lucide-react'
import { toast } from 'sonner'

import { Alert, AlertDescription, AlertTitle } from '@/components/ui/alert'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from '@/components/ui/card'
import { Input } from '@/components/ui/input'
import { ScrollArea } from '@/components/ui/scroll-area'
import {
  Sheet,
  SheetContent,
  SheetDescription,
  SheetHeader,
  SheetTitle,
} from '@/components/ui/sheet'
import { Switch } from '@/components/ui/switch'
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs'
import { Textarea } from '@/components/ui/textarea'
import {
  api,
  type SkillFilesResponse,
  type SkillItem,
} from '@/lib/jagent'

const SOURCE_LABELS: Record<string, string> = {
  builtin: '内置',
  markdown: 'SKILL.md',
  url: 'URL 导入',
  local: '本地技能包',
  manual: '手动创建',
}

function toSkillSlashCommand(skill: SkillItem): string {
  const slug = skill.name
    .trim()
    .toLowerCase()
    .replace(/[^a-z0-9_-]+/g, '-')
    .replace(/-{2,}/g, '-')
    .replace(/^[-_]+|[-_]+$/g, '')
  return `/${slug || skill.id} `
}

export function SkillsTab() {
  const navigate = useNavigate()
  const [skills, setSkills] = useState<SkillItem[]>([])
  const [loading, setLoading] = useState(true)
  const [showImport, setShowImport] = useState(false)
  const [showCreate, setShowCreate] = useState(false)

  // 3-in-1 SKILL.md import states
  const [importMode, setImportMode] = useState<'paste' | 'url' | 'local_path'>('paste')
  const [mdContent, setMdContent] = useState('')
  const [importUrl, setImportUrl] = useState('')
  const [localPath, setLocalPath] = useState('')
  const [importing, setImporting] = useState(false)

  // Manual create states
  const [name, setName] = useState('')
  const [description, setDescription] = useState('')
  const [triggersText, setTriggersText] = useState('')
  const [capabilitiesText, setCapabilitiesText] = useState('')
  const [instructions, setInstructions] = useState('')
  const [promptTemplate, setPromptTemplate] = useState('')
  const [submitting, setSubmitting] = useState(false)

  // Source audit drawer states
  const [drawerOpen, setDrawerOpen] = useState(false)
  const [drawerLoading, setDrawerLoading] = useState(false)
  const [drawerData, setDrawerData] = useState<SkillFilesResponse | null>(null)
  const [activeFilePath, setActiveFilePath] = useState<string>('SKILL.md')
  const drawerSeqRef = useRef(0)

  useEffect(() => {
    let cancelled = false
    api
      .listSkills()
      .then((res) => {
        if (!cancelled) setSkills(res.items ?? [])
      })
      .catch((err) => {
        if (!cancelled) {
          toast.error(err instanceof Error ? err.message : '加载技能列表失败')
        }
      })
      .finally(() => {
        if (!cancelled) setLoading(false)
      })
    return () => {
      cancelled = true
    }
  }, [])

  const toggleSkill = async (skill: SkillItem, enabled: boolean) => {
    try {
      const updated = await api.updateSkill(skill.id, { enabled })
      setSkills((prev) =>
        prev.map((item) => (item.id === skill.id ? updated : item))
      )
      toast.success(enabled ? `已启用「${skill.name}」` : `已停用「${skill.name}」`)
    } catch (err) {
      toast.error(err instanceof Error ? err.message : '更新技能状态失败')
    }
  }

  const removeSkill = async (skill: SkillItem) => {
    try {
      await api.deleteSkill(skill.id)
      setSkills((prev) => prev.filter((item) => item.id !== skill.id))
      toast.success(`已删除「${skill.name}」`)
    } catch (err) {
      toast.error(err instanceof Error ? err.message : '删除技能失败')
    }
  }

  const openInWorkbench = (skill: SkillItem) => {
    const prefill = skill.prompt_template.trim() || toSkillSlashCommand(skill)
    window.sessionStorage.setItem('jagent_prefill_prompt', prefill)
    void navigate({ to: '/' })
  }

  const openSourceDrawer = async (skill: SkillItem) => {
    const seq = ++drawerSeqRef.current
    setDrawerOpen(true)
    setDrawerLoading(true)
    setDrawerData(null)
    try {
      const data = await api.getSkillFiles(skill.id)
      if (drawerSeqRef.current !== seq) return
      setDrawerData(data)
      setActiveFilePath(data.files[0]?.path ?? 'SKILL.md')
    } catch (err) {
      if (drawerSeqRef.current !== seq) return
      toast.error(err instanceof Error ? err.message : '读取技能源码失败')
      setDrawerOpen(false)
    } finally {
      if (drawerSeqRef.current === seq) {
        setDrawerLoading(false)
      }
    }
  }

  const handleImport = async () => {
    setImporting(true)
    try {
      let item: SkillItem
      if (importMode === 'paste') {
        if (!mdContent.trim()) {
          toast.error('请粘贴 SKILL.md 内容')
          return
        }
        item = await api.importSkill({ mode: 'paste', content: mdContent })
      } else if (importMode === 'url') {
        if (!importUrl.trim()) {
          toast.error('请输入 SKILL.md 的 http(s) URL')
          return
        }
        item = await api.importSkill({ mode: 'url', url: importUrl.trim() })
      } else {
        if (!localPath.trim()) {
          toast.error('请输入包含 SKILL.md 的本地目录路径')
          return
        }
        item = await api.importSkill({ mode: 'local_path', path: localPath.trim() })
      }
      setSkills((prev) => [item, ...prev.filter((s) => s.id !== item.id)])
      setMdContent('')
      setImportUrl('')
      setLocalPath('')
      setShowImport(false)
      if ((item.risk_warnings?.length ?? 0) > 0) {
        toast.warning(`已导入「${item.name}」，但检测到 ${item.risk_warnings?.length} 项安全提示，建议查看源码审计`)
      } else {
        toast.success(`已导入技能「${item.name}」`)
      }
    } catch (err) {
      toast.error(err instanceof Error ? err.message : '导入 SKILL.md 失败')
    } finally {
      setImporting(false)
    }
  }

  const handleCreate = async () => {
    if (!name.trim() || !instructions.trim()) {
      toast.error('请填写技能名称和执行 SOP 指令')
      return
    }
    setSubmitting(true)
    try {
      const created = await api.createSkill({
        name: name.trim(),
        description: description.trim(),
        triggers: triggersText
          .split(/[,，\n]/)
          .map((s) => s.trim())
          .filter(Boolean),
        recommended_capabilities: capabilitiesText
          .split(/[,，\n]/)
          .map((s) => s.trim())
          .filter(Boolean),
        instructions: instructions.trim(),
        prompt_template: promptTemplate.trim(),
      })
      setSkills((prev) => [...prev, created])
      setName('')
      setDescription('')
      setTriggersText('')
      setCapabilitiesText('')
      setInstructions('')
      setPromptTemplate('')
      setShowCreate(false)
      toast.success(`已创建技能「${created.name}」`)
    } catch (err) {
      toast.error(err instanceof Error ? err.message : '创建技能失败')
    } finally {
      setSubmitting(false)
    }
  }

  const activeFile = drawerData?.files.find((f) => f.path === activeFilePath) ?? drawerData?.files[0]

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h2 className="text-lg font-semibold">技能包 (SKILL.md)</h2>
          <p className="text-sm text-muted-foreground">
            兼容 Agent Skills (SKILL.md + scripts/) 标准；支持粘贴、URL 或本地目录导入，内嵌脚本仅只读投放至隔离沙箱，绝不绕过审批。
          </p>
        </div>
        <div className="flex items-center gap-2">
          <Button
            variant={showImport ? 'secondary' : 'default'}
            size="sm"
            onClick={() => {
              setShowImport((v) => !v)
              if (!showImport) setShowCreate(false)
            }}
          >
            <Upload className="mr-1.5 size-4" />
            {showImport ? '收起导入' : '导入 SKILL.md'}
          </Button>
          <Button
            variant={showCreate ? 'secondary' : 'outline'}
            size="sm"
            onClick={() => {
              setShowCreate((v) => !v)
              if (!showCreate) setShowImport(false)
            }}
          >
            <Plus className="mr-1.5 size-4" />
            {showCreate ? '收起表单' : '手动新建'}
          </Button>
        </div>
      </div>

      {showImport && (
        <Card>
          <CardHeader className="pb-3">
            <CardTitle className="text-base">导入标准 SKILL.md 技能包</CardTitle>
            <CardDescription>
              支持 YAML frontmatter (`name` / `description` / `version` / `triggers` / `allowed-tools`) 与静态安全扫描。
            </CardDescription>
          </CardHeader>
          <CardContent className="space-y-3">
            <Tabs
              value={importMode}
              onValueChange={(v) => setImportMode(v as 'paste' | 'url' | 'local_path')}
            >
              <TabsList>
                <TabsTrigger value="paste">
                  <FileCode2 className="mr-1.5 size-3.5" />
                  粘贴 SKILL.md
                </TabsTrigger>
                <TabsTrigger value="url">
                  <Link2 className="mr-1.5 size-3.5" />
                  URL 导入
                </TabsTrigger>
                <TabsTrigger value="local_path">
                  <FolderOpen className="mr-1.5 size-3.5" />
                  本地目录
                </TabsTrigger>
              </TabsList>

              <TabsContent value="paste" className="mt-3 space-y-2">
                <Textarea
                  rows={8}
                  placeholder={`---\nname: my-skill\ndescription: 一句话说明用途\nversion: 1.0.0\ntriggers: [关键词1, 关键词2]\nallowed-tools: [fs.read, code_runner]\n---\n\n# 执行步骤\n1. ...`}
                  value={mdContent}
                  onChange={(e) => setMdContent(e.target.value)}
                  className="font-mono text-xs"
                />
              </TabsContent>

              <TabsContent value="url" className="mt-3 space-y-2">
                <Input
                  placeholder="https://raw.githubusercontent.com/.../SKILL.md"
                  value={importUrl}
                  onChange={(e) => setImportUrl(e.target.value)}
                />
                <p className="text-xs text-muted-foreground">
                  仅允许 http/https，单文件上限 256KB，超时 10 秒。
                </p>
              </TabsContent>

              <TabsContent value="local_path" className="mt-3 space-y-2">
                <Input
                  placeholder="例如 D:\skills\my-skill-pack （目录内需包含 SKILL.md，可选 scripts/）"
                  value={localPath}
                  onChange={(e) => setLocalPath(e.target.value)}
                />
                <p className="text-xs text-muted-foreground">
                  会复制目录内的 SKILL.md 与 scripts/ 到本地技能库，执行前只读投放至任务隔离工作区。
                </p>
              </TabsContent>
            </Tabs>

            <div className="flex justify-end gap-2">
              <Button variant="ghost" size="sm" onClick={() => setShowImport(false)}>
                取消
              </Button>
              <Button size="sm" disabled={importing} onClick={handleImport}>
                {importing ? '导入并扫描中…' : '导入并安全扫描'}
              </Button>
            </div>
          </CardContent>
        </Card>
      )}

      {showCreate && (
        <Card>
          <CardHeader className="pb-3">
            <CardTitle className="text-base">手动新建自定义技能</CardTitle>
            <CardDescription>
              启用后，命中触发词或以 `/技能名` 调用时自动注入规划与执行上下文。
            </CardDescription>
          </CardHeader>
          <CardContent className="space-y-3">
            <div className="grid gap-3 md:grid-cols-2">
              <Input
                placeholder="技能名称（例如：周报汇总）"
                value={name}
                onChange={(e) => setName(e.target.value)}
              />
              <Input
                placeholder="触发词（逗号分隔，例如：周报, 总结, report）"
                value={triggersText}
                onChange={(e) => setTriggersText(e.target.value)}
              />
            </div>
            <Input
              placeholder="一句话描述这个技能做什么"
              value={description}
              onChange={(e) => setDescription(e.target.value)}
            />
            <Input
              placeholder="推荐工具能力（逗号分隔，可选，例如：fs.read, code_runner）"
              value={capabilitiesText}
              onChange={(e) => setCapabilitiesText(e.target.value)}
            />
            <Textarea
              rows={4}
              placeholder="标准执行 SOP 指令（Markdown / 步骤说明）"
              value={instructions}
              onChange={(e) => setInstructions(e.target.value)}
            />
            <Input
              placeholder="工作台一键预填提示词（可选，留空将自动使用 /技能名）"
              value={promptTemplate}
              onChange={(e) => setPromptTemplate(e.target.value)}
            />
            <div className="flex justify-end gap-2">
              <Button variant="ghost" size="sm" onClick={() => setShowCreate(false)}>
                取消
              </Button>
              <Button size="sm" disabled={submitting} onClick={handleCreate}>
                {submitting ? '保存中…' : '保存技能'}
              </Button>
            </div>
          </CardContent>
        </Card>
      )}

      {loading ? (
        <div className="text-sm text-muted-foreground">正在加载技能…</div>
      ) : skills.length === 0 ? (
        <Card>
          <CardContent className="py-8 text-center text-sm text-muted-foreground">
            暂无技能，点击右上角「导入 SKILL.md」或「手动新建」。
          </CardContent>
        </Card>
      ) : (
        <div className="grid gap-3 md:grid-cols-2">
          {skills.map((skill) => {
            const riskCount = skill.risk_warnings?.length ?? 0
            const scriptCount = skill.scripts?.length ?? 0
            const sourceLabel = SOURCE_LABELS[skill.source_type ?? ''] ?? (skill.builtin ? '内置' : '自定义')

            return (
              <Card key={skill.id} className={skill.enabled ? '' : 'opacity-65'}>
                <CardHeader className="pb-2">
                  <div className="flex items-start justify-between gap-2">
                    <div className="min-w-0 space-y-1">
                      <div className="flex flex-wrap items-center gap-1.5">
                        <CardTitle className="truncate text-base">{skill.name}</CardTitle>
                        <Badge variant="outline" className="text-[11px]">
                          v{skill.version || '1.0.0'}
                        </Badge>
                        <Badge variant="secondary" className="text-[11px]">
                          {sourceLabel}
                        </Badge>
                        {scriptCount > 0 && (
                          <Badge variant="outline" className="text-[11px]">
                            <Code2 className="mr-1 size-3" />
                            {scriptCount} 个脚本
                          </Badge>
                        )}
                        {riskCount > 0 && (
                          <Badge variant="destructive" className="text-[11px]">
                            <AlertTriangle className="mr-1 size-3" />
                            {riskCount} 项风险提示
                          </Badge>
                        )}
                      </div>
                      <CardDescription className="line-clamp-2 text-xs">
                        {skill.description || '暂无描述'}
                      </CardDescription>
                    </div>
                    <Switch
                      checked={skill.enabled}
                      onCheckedChange={(checked) => void toggleSkill(skill, checked)}
                      aria-label={`启用 ${skill.name}`}
                    />
                  </div>
                </CardHeader>
                <CardContent className="space-y-3 text-xs">
                  {skill.triggers.length > 0 && (
                    <div className="flex flex-wrap gap-1">
                      {skill.triggers.map((t) => (
                        <Badge key={t} variant="outline" className="font-normal">
                          {t}
                        </Badge>
                      ))}
                    </div>
                  )}
                  <p className="line-clamp-3 whitespace-pre-wrap rounded-md bg-muted/40 p-2 text-muted-foreground">
                    {skill.instructions}
                  </p>
                  <div className="flex items-center justify-between gap-2 pt-1">
                    <div className="flex items-center gap-1.5">
                      <Button
                        variant="secondary"
                        size="sm"
                        onClick={() => openInWorkbench(skill)}
                      >
                        <Sparkles className="mr-1.5 size-3.5" />
                        在工作台使用
                      </Button>
                      <Button
                        variant="outline"
                        size="sm"
                        onClick={() => void openSourceDrawer(skill)}
                      >
                        <FileCode2 className="mr-1.5 size-3.5" />
                        查看源码
                      </Button>
                    </div>
                    {!skill.builtin && (
                      <Button
                        variant="ghost"
                        size="sm"
                        className="text-destructive hover:text-destructive"
                        onClick={() => void removeSkill(skill)}
                      >
                        <Trash2 className="mr-1 size-3.5" />
                        删除
                      </Button>
                    )}
                  </div>
                </CardContent>
              </Card>
            )
          })}
        </div>
      )}

      <Sheet open={drawerOpen} onOpenChange={setDrawerOpen}>
        <SheetContent className="w-full sm:max-w-2xl">
          <SheetHeader>
            <SheetTitle>{drawerData?.name ?? '技能源码审计'}</SheetTitle>
            <SheetDescription>
              {drawerData
                ? `版本 v${drawerData.version} · 来源：${SOURCE_LABELS[drawerData.source_type] ?? drawerData.source_type}${drawerData.source_ref ? ` (${drawerData.source_ref})` : ''}`
                : '正在读取 SKILL.md 与附带脚本…'}
            </SheetDescription>
          </SheetHeader>

          <div className="mt-4 space-y-3">
            {drawerLoading && (
              <div className="text-sm text-muted-foreground">正在加载源码文件…</div>
            )}

            {!drawerLoading && drawerData && (
              <>
                {drawerData.risk_warnings.length > 0 && (
                  <Alert variant="destructive">
                    <AlertTriangle className="size-4" />
                    <AlertTitle>静态安全扫描提示</AlertTitle>
                    <AlertDescription>
                      <ul className="mt-1 list-disc space-y-0.5 pl-4 text-xs">
                        {drawerData.risk_warnings.map((w) => (
                          <li key={w}>{w}</li>
                        ))}
                      </ul>
                    </AlertDescription>
                  </Alert>
                )}

                {drawerData.files.length > 1 && (
                  <div className="flex flex-wrap gap-1.5">
                    {drawerData.files.map((file) => (
                      <Button
                        key={file.path}
                        size="sm"
                        variant={activeFile?.path === file.path ? 'default' : 'outline'}
                        onClick={() => setActiveFilePath(file.path)}
                      >
                        {file.path}
                      </Button>
                    ))}
                  </div>
                )}

                {activeFile && (
                  <ScrollArea className="h-[60vh] rounded-md border bg-muted/30 p-3">
                    <pre className="whitespace-pre-wrap break-words font-mono text-xs leading-relaxed">
                      {activeFile.content}
                    </pre>
                  </ScrollArea>
                )}
              </>
            )}
          </div>
        </SheetContent>
      </Sheet>
    </div>
  )
}
