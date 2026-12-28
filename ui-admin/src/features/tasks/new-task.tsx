import { useState } from 'react'
import { Link } from '@tanstack/react-router'
import { useQuery } from '@tanstack/react-query'
import { ArrowUpRight, Play, Plus, Server } from 'lucide-react'
import { toast } from 'sonner'
import { api, friendlyErrorMessage, type ChatReply } from '@/lib/jagent'
import { AppHeader } from '@/components/layout/app-header'
import { Main } from '@/components/layout/main'
import { PageHeader } from '@/components/page-header'
import { StatusBadge } from '@/components/status-badge'
import { ErrorState } from '@/components/error-state'
import { Button } from '@/components/ui/button'
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from '@/components/ui/card'
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select'
import { Textarea } from '@/components/ui/textarea'

export function NewTask() {
  const environments = useQuery({
    queryKey: ['environments'],
    queryFn: () => api.listEnvironments(),
    staleTime: 30_000,
  })
  const [envId, setEnvId] = useState('')
  const [prompt, setPrompt] = useState('')
  const [busy, setBusy] = useState(false)
  const [reply, setReply] = useState<ChatReply | null>(null)
  const [lastInput, setLastInput] = useState('')

  const envs = environments.data?.environments ?? []
  const activeId = environments.data?.active ?? ''
  const selected = envId || activeId || envs[0]?.env_id || ''

  async function start() {
    const text = prompt.trim()
    if (!text || busy) return
    if (!selected) {
      toast.error('先选择一个被测环境。')
      return
    }
    setBusy(true)
    setReply(null)
    try {
      if (selected !== activeId) {
        await api.activateEnvironment(selected)
        toast.success('已激活环境；这一轮使用它')
      }
      const result = await api.chat(text)
      setLastInput(text)
      setReply(result)
    } catch (error) {
      toast.error(friendlyErrorMessage(error))
    } finally {
      setBusy(false)
    }
  }

  async function choose(value: string) {
    if (!reply?.slot) return
    setBusy(true)
    try {
      const result = await api.chat(lastInput, { [reply.slot]: value }, reply.session_id)
      setReply(result)
    } catch (error) {
      toast.error(friendlyErrorMessage(error))
    } finally {
      setBusy(false)
    }
  }

  async function decide(value: 'approve' | 'reject') {
    if (!reply?.run_id) return
    setBusy(true)
    try {
      const result = await api.decide(reply.run_id, value)
      setReply(result)
    } catch (error) {
      toast.error(friendlyErrorMessage(error))
    } finally {
      setBusy(false)
    }
  }

  return (
    <>
      <AppHeader />
      <Main fluid className='flex flex-1 flex-col gap-6'>
        <PageHeader
          title='新建任务'
          description='选环境，说一句你要做的事。运行时会先给计划，遇到不可逆操作会停下来等你确认。'
        />

        {environments.error ? (
          <ErrorState
            message={String(environments.error)}
            onRetry={() => void environments.refetch()}
          />
        ) : null}

        <Card>
          <CardHeader>
            <CardTitle className='text-base'>目标</CardTitle>
            <CardDescription>自然语言即可；环境决定工具实际打到哪。</CardDescription>
          </CardHeader>
          <CardContent className='space-y-3'>
            <div className='flex flex-wrap items-center gap-2'>
              <Server className='size-4 text-muted-foreground' />
              <Select value={selected} onValueChange={setEnvId}>
                <SelectTrigger className='w-64'>
                  <SelectValue placeholder='选择被测环境' />
                </SelectTrigger>
                <SelectContent>
                  {envs.map((env) => (
                    <SelectItem key={env.env_id} value={env.env_id}>
                      {env.name || env.env_id}
                      {env.env_id === activeId ? '（当前）' : ''}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
              <Button variant='link' size='sm' asChild>
                <Link to='/environments'>管理环境</Link>
              </Button>
            </div>

            <Textarea
              rows={5}
              value={prompt}
              placeholder='例如：跑一遍下单主链路，确认下单、支付、回调三个接口都正常，并核对订单状态。'
              onChange={(event) => setPrompt(event.target.value)}
            />

            <div className='flex items-center gap-2'>
              <Button onClick={() => void start()} disabled={busy || !prompt.trim()}>
                <Play className='size-4' />
                {busy ? '运行中…' : '开始'}
              </Button>
              <span className='text-xs text-muted-foreground'>
                运行可能持续一段时间；需要确认时会停在卡片里。
              </span>
            </div>
          </CardContent>
        </Card>

        {reply ? (
          <Card>
            <CardHeader>
              <CardTitle className='flex items-center gap-2 text-base'>
                运行结果
                {reply.run_id ? <StatusBadge status={reply.status} /> : null}
              </CardTitle>
              <CardDescription>
                {reply.run_id ? `run ${reply.run_id}` : '本次对话没有产生运行'}
              </CardDescription>
            </CardHeader>
            <CardContent className='space-y-3'>
              {reply.delivery?.facts ? (
                <pre className='max-h-60 overflow-auto rounded-md border bg-muted/40 p-3 text-xs whitespace-pre-wrap'>
                  {reply.delivery.facts}
                </pre>
              ) : null}
              <p className='text-sm leading-6 whitespace-pre-wrap'>
                {reply.delivery?.interpretation || reply.message}
              </p>

              {reply.choices?.length ? (
                <div className='flex flex-wrap gap-2 border-t pt-3'>
                  {reply.choices.map((choice) => (
                    <Button
                      key={choice.value}
                      variant='outline'
                      size='sm'
                      onClick={() => void choose(choice.value)}
                      disabled={busy}
                    >
                      {choice.label}
                    </Button>
                  ))}
                </div>
              ) : null}

              {reply.approval ? (
                <div className='space-y-2 rounded-lg border border-amber-300 bg-amber-50/60 p-3 dark:border-amber-900 dark:bg-amber-950/30'>
                  <p className='text-sm font-medium'>这一步需要你确认</p>
                  <pre className='max-h-40 overflow-auto rounded-md bg-background/70 p-2 font-mono text-xs whitespace-pre-wrap'>
                    {reply.approval.what}
                  </pre>
                  <div className='flex gap-2'>
                    <Button size='sm' onClick={() => void decide('approve')} disabled={busy}>
                      批准并继续
                    </Button>
                    <Button
                      variant='outline'
                      size='sm'
                      onClick={() => void decide('reject')}
                      disabled={busy}
                    >
                      拒绝
                    </Button>
                  </div>
                </div>
              ) : null}

              <div className='flex flex-wrap gap-2 border-t pt-3'>
                {reply.session_id ? (
                  <Button variant='outline' size='sm' asChild>
                    <Link to='/tasks/$sessionId' params={{ sessionId: reply.session_id }}>
                      <Plus className='size-4' />
                      打开任务
                    </Link>
                  </Button>
                ) : null}
                {reply.run_id ? (
                  <Button variant='outline' size='sm' asChild>
                    <Link to='/runs/$runId' params={{ runId: reply.run_id }}>
                      看运行详情
                      <ArrowUpRight className='size-4' />
                    </Link>
                  </Button>
                ) : null}
              </div>
            </CardContent>
          </Card>
        ) : null}
      </Main>
    </>
  )
}
