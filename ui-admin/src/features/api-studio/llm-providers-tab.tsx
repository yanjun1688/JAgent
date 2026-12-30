import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { CheckCircle2, Plus, PlugZap, Star, Trash2 } from 'lucide-react'
import { toast } from 'sonner'
import {
  api,
  friendlyErrorMessage,
  type LlmProviderItem,
  type LlmProviderTestResult,
} from '@/lib/jagent'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select'

const PRESETS: Record<string, { base_url: string; model: string }> = {
  deepseek: { base_url: 'https://api.deepseek.com/v1', model: 'deepseek-chat' },
  openai: { base_url: 'https://api.openai.com/v1', model: 'gpt-4o-mini' },
  anthropic: { base_url: 'https://api.anthropic.com/v1', model: 'claude-3-7-sonnet' },
  gemini: {
    base_url: 'https://generativelanguage.googleapis.com/v1beta/openai',
    model: 'gemini-2.5-flash',
  },
  ollama: { base_url: 'http://127.0.0.1:11434/v1', model: 'qwen2.5:14b' },
  custom: { base_url: '', model: '' },
}

export function LlmProvidersTab() {
  const qc = useQueryClient()
  const listQuery = useQuery({
    queryKey: ['llm-providers'],
    queryFn: () => api.listLlmProviders(),
  })

  const [name, setName] = useState('')
  const [ptype, setPtype] = useState('deepseek')
  const [baseUrl, setBaseUrl] = useState(PRESETS.deepseek.base_url)
  const [apiKey, setApiKey] = useState('')
  const [model, setModel] = useState(PRESETS.deepseek.model)
  const [testResults, setTestResults] = useState<
    Record<string, LlmProviderTestResult>
  >({})

  const createMut = useMutation({
    mutationFn: () =>
      api.createLlmProvider({
        name: name.trim() || undefined,
        provider_type: ptype,
        base_url: baseUrl.trim(),
        api_key: apiKey.trim(),
        model: model.trim(),
        is_default: (listQuery.data?.providers.length ?? 0) === 0,
      }),
    onSuccess: () => {
      toast.success('已保存 BYO-LLM 提供商')
      setName('')
      setApiKey('')
      void qc.invalidateQueries({ queryKey: ['llm-providers'] })
    },
    onError: (err) => toast.error(friendlyErrorMessage(err)),
  })

  const defaultMut = useMutation({
    mutationFn: (id: string) => api.setDefaultLlmProvider(id),
    onSuccess: (item: LlmProviderItem) => {
      toast.success(`已热切换默认模型为 ${item.model}`)
      void qc.invalidateQueries({ queryKey: ['llm-providers'] })
    },
    onError: (err) => toast.error(friendlyErrorMessage(err)),
  })

  const testMut = useMutation({
    mutationFn: (id: string) => api.testLlmProvider(id),
    onSuccess: (res) => {
      setTestResults((prev) => ({ ...prev, [res.provider_id]: res }))
      if (res.ok) {
        toast.success(`连通成功 (${res.latency_ms}ms)`)
      } else {
        toast.error(`连通失败：${res.error}`)
      }
    },
    onError: (err) => toast.error(friendlyErrorMessage(err)),
  })

  const deleteMut = useMutation({
    mutationFn: (id: string) => api.deleteLlmProvider(id),
    onSuccess: () => {
      toast.success('已删除模型配置')
      void qc.invalidateQueries({ queryKey: ['llm-providers'] })
    },
    onError: (err) => toast.error(friendlyErrorMessage(err)),
  })

  const providers = listQuery.data?.providers ?? []

  return (
    <div className='grid gap-4 lg:grid-cols-[360px_1fr]'>
      <Card>
        <CardHeader className='pb-3'>
          <CardTitle className='flex items-center gap-2 text-sm'>
            <Plus className='size-4' />
            新增 BYO-LLM 模型
          </CardTitle>
        </CardHeader>
        <CardContent className='space-y-3 text-xs'>
          <div className='space-y-1'>
            <Label>厂商预设</Label>
            <Select
              value={ptype}
              onValueChange={(v) => {
                setPtype(v)
                if (PRESETS[v]?.base_url) setBaseUrl(PRESETS[v].base_url)
                if (PRESETS[v]?.model) setModel(PRESETS[v].model)
              }}
            >
              <SelectTrigger className='h-8 text-xs'>
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                <SelectItem value='deepseek'>DeepSeek</SelectItem>
                <SelectItem value='openai'>OpenAI</SelectItem>
                <SelectItem value='anthropic'>Anthropic (Claude)</SelectItem>
                <SelectItem value='gemini'>Google Gemini</SelectItem>
                <SelectItem value='ollama'>本地 Ollama</SelectItem>
                <SelectItem value='custom'>自定义 OpenAI 兼容端点</SelectItem>
              </SelectContent>
            </Select>
          </div>
          <div className='space-y-1'>
            <Label>显示名称（可选）</Label>
            <Input
              className='h-8 text-xs'
              placeholder='例如：公司网关 / 个人 DeepSeek'
              value={name}
              onChange={(e) => setName(e.target.value)}
            />
          </div>
          <div className='space-y-1'>
            <Label>Base URL</Label>
            <Input
              className='h-8 font-mono text-xs'
              value={baseUrl}
              onChange={(e) => setBaseUrl(e.target.value)}
            />
          </div>
          <div className='space-y-1'>
            <Label>Model</Label>
            <Input
              className='h-8 font-mono text-xs'
              value={model}
              onChange={(e) => setModel(e.target.value)}
            />
          </div>
          <div className='space-y-1'>
            <Label>API Key（仅服务端加密留存，永不回传前端）</Label>
            <Input
              type='password'
              className='h-8 font-mono text-xs'
              placeholder={ptype === 'ollama' ? 'Ollama 可留空' : 'sk-...'}
              value={apiKey}
              onChange={(e) => setApiKey(e.target.value)}
            />
          </div>
          <Button
            size='sm'
            className='w-full'
            disabled={createMut.isPending || !baseUrl.trim() || !model.trim()}
            onClick={() => createMut.mutate()}
          >
            保存配置
          </Button>
        </CardContent>
      </Card>

      <Card>
        <CardHeader className='pb-3'>
          <div className='flex items-center justify-between'>
            <CardTitle className='text-sm'>
              已配置模型（当前生效：{listQuery.data?.active_model || '未配置'}）
            </CardTitle>
          </div>
        </CardHeader>
        <CardContent className='space-y-2.5'>
          {providers.length === 0 ? (
            <p className='py-8 text-center text-xs text-muted-foreground'>
              暂无模型配置，请在左侧添加自己的 API Key（BYO-LLM）。
            </p>
          ) : (
            providers.map((p) => {
              const tr = testResults[p.id]
              return (
                <div
                  key={p.id}
                  className='flex flex-wrap items-center justify-between gap-2 rounded-md border p-3 text-xs'
                >
                  <div className='min-w-0 space-y-1'>
                    <div className='flex items-center gap-1.5'>
                      <span className='font-medium'>{p.name}</span>
                      <Badge variant='outline' className='text-[10px]'>
                        {p.provider_type}
                      </Badge>
                      {p.is_default ? (
                        <Badge className='gap-1 text-[10px]'>
                          <CheckCircle2 className='size-3' />
                          默认生效
                        </Badge>
                      ) : null}
                    </div>
                    <div className='font-mono text-[11px] text-muted-foreground'>
                      {p.model} · {p.base_url} · Key: {p.key_hint || '无'}
                    </div>
                    {tr ? (
                      <div
                        className={
                          tr.ok
                            ? 'text-[11px] text-emerald-600'
                            : 'text-[11px] text-destructive'
                        }
                      >
                        {tr.ok
                          ? `探测成功 (${tr.latency_ms}ms): ${tr.reply_excerpt}`
                          : `探测失败 (${tr.latency_ms}ms): ${tr.error}`}
                      </div>
                    ) : null}
                  </div>
                  <div className='flex items-center gap-1.5'>
                    <Button
                      size='sm'
                      variant='outline'
                      className='h-7 gap-1 px-2 text-xs'
                      disabled={testMut.isPending}
                      onClick={() => testMut.mutate(p.id)}
                    >
                      <PlugZap className='size-3' />
                      测试连通
                    </Button>
                    {!p.is_default ? (
                      <Button
                        size='sm'
                        variant='secondary'
                        className='h-7 gap-1 px-2 text-xs'
                        disabled={defaultMut.isPending}
                        onClick={() => defaultMut.mutate(p.id)}
                      >
                        <Star className='size-3' />
                        设为默认
                      </Button>
                    ) : null}
                    <Button
                      size='sm'
                      variant='ghost'
                      className='h-7 px-2 text-destructive'
                      disabled={deleteMut.isPending}
                      onClick={() => deleteMut.mutate(p.id)}
                    >
                      <Trash2 className='size-3.5' />
                    </Button>
                  </div>
                </div>
              )
            })
          )}
        </CardContent>
      </Card>
    </div>
  )
}
