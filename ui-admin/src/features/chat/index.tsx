import { useEffect, useMemo, useRef, useState } from 'react'

let sessionLoadToken = 0
import { Link } from '@tanstack/react-router'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import {
  Activity,
  Check,
  CheckCircle2,
  Copy,
  FolderOpen,
  Layers,
  Loader2,
  MessageSquare,
  PanelRightClose,
  PanelRightOpen,
  Plus,
  Search,
  Send,
  ShieldAlert,
  Sparkles,
  Square,
  XCircle,
} from 'lucide-react'
import { toast } from 'sonner'
import {
  api,
  friendlyErrorMessage,
  type ChatReply,
  type DeliveryDocumentView,
  type JobView,
  type SessionSummary,
} from '@/lib/jagent'
import { formatTime } from '@/lib/format'
import { cn } from '@/lib/utils'
import { readSessionFromUrl, writeSessionToUrl } from '@/lib/session-url'
import { useDeveloperMode } from '@/context/developer-mode-context'
import { DeliveryDocuments } from '@/components/delivery-documents'
import { AppHeader } from '@/components/layout/app-header'
import { Main } from '@/components/layout/main'
import { ApprovalCountdown } from '@/components/approval-countdown'
import { MarkdownContent } from '@/components/markdown-content'
import { StatusBadge } from '@/components/status-badge'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card'
import { Input } from '@/components/ui/input'
import { Textarea } from '@/components/ui/textarea'
import { RunTracker } from './run-tracker'

type UiMessage = {
  id: string
  role: 'you' | 'agent'
  text: string
  facts?: string
  documents?: DeliveryDocumentView[]
  at: number
}

type SessionKindFilter = 'all' | 'chat' | 'job'
const CHAT_EXAMPLES = [
  '列出当前工作区文件并总结目录结构',
  '用 explore 排查目录中的线索并汇总发现',
  '用 code_runner 写 Python 脚本计算 [12, 25, 38, 45] 的均值与标准差',
]

const JOB_EXAMPLES = [
  '分阶段调研比亚迪最新财报与资产负债率，生成 byd_brief.md 跨源快报',
  '对比贵州茅台与宁德时代近 20 日行情表现，输出对比分析报告',
]

const JOB_STREAM_EVENTS = [
  'job.started',
  'job.epoch_started',
  'run.started',
  'plan.proposed',
  'plan.frozen',
  'step.started',
  'step.finished',
  'run.completed',
  'job.checkpoint',
  'job.rollup',
  'job.decided',
  'job.finished',
]

function workspaceHintOf(sessionId: string): string {
  if (!sessionId) return ''
  if (sessionId.startsWith('job:')) {
    return `jobs/${sessionId.slice(4)}/ws`
  }
  return `ws/sessions/${sessionId}`
}

function describeApproval(what: string): { title: string; risk: string } {
  const lower = what.toLowerCase()
  if (lower.includes('code_runner')) {
    return { title: '沙箱代码执行', risk: '将在隔离沙箱中生成并运行 Python 脚本' }
  }
  if (lower.includes('fs.delete')) {
    return { title: '删除文件（不可逆）', risk: '将从工作区删除目标文件，无法撤销' }
  }
  if (lower.includes('shell.exec')) {
    return { title: '执行系统命令（不可逆）', risk: '将在沙箱中执行 Shell 命令' }
  }
  return { title: '高风险操作确认', risk: '该步骤需要人工确认后才会继续执行' }
}

function FactsList({ facts }: { facts: string }) {
  const lines = facts
    .split('\n')
    .map((line) => line.trim())
    .filter(Boolean)

  return (
    <details className='rounded-lg border bg-muted/30 px-3 py-2 text-xs'>
      <summary className='cursor-pointer font-medium text-muted-foreground select-none hover:text-foreground'>
        查看执行依据（{lines.length} 项）
      </summary>
      <div className='mt-2 space-y-1.5 border-t pt-2'>
        {lines.map((line, idx) => {
          const matched = /^([✓✗])\s+(\S+)\s+(\S+)\s+\[([^\]]+)\](.*)$/.exec(
            line
          )
          if (!matched) {
            return (
              <pre
                key={idx}
                className='font-mono text-[11px] whitespace-pre-wrap text-muted-foreground'
              >
                {line}
              </pre>
            )
          }
          const [, mark, stepId, tool, status, detail] = matched
          const ok = mark === '✓'
          return (
            <div
              key={idx}
              className='flex flex-wrap items-center gap-2 rounded border bg-background/70 px-2 py-1'
            >
              {ok ? (
                <CheckCircle2 className='size-3.5 shrink-0 text-emerald-600 dark:text-emerald-400' />
              ) : (
                <XCircle className='size-3.5 shrink-0 text-destructive' />
              )}
              <span className='font-mono text-[11px] text-muted-foreground'>
                {stepId}
              </span>
              <span className='font-mono text-[11px] font-medium'>{tool}</span>
              <Badge variant='outline' className='h-4 px-1.5 text-[10px]'>
                {status}
              </Badge>
              {detail.trim() ? (
                <span className='text-[11px] text-muted-foreground'>
                  {detail.trim()}
                </span>
              ) : null}
            </div>
          )
        })}
      </div>
    </details>
  )
}

function CopyMarkdownButton({ text }: { text: string }) {
  const [copied, setCopied] = useState(false)

  function copy() {
    void navigator.clipboard.writeText(text).then(() => {
      setCopied(true)
      window.setTimeout(() => setCopied(false), 1500)
    })
  }

  return (
    <button
      type='button'
      onClick={copy}
      className='inline-flex items-center gap-1 rounded px-1.5 py-0.5 text-[11px] text-muted-foreground transition-colors hover:bg-muted hover:text-foreground'
    >
      {copied ? (
        <>
          <Check className='size-3' />
          已复制
        </>
      ) : (
        <>
          <Copy className='size-3' />
          复制 Markdown
        </>
      )}
    </button>
  )
}

function PendingReplyCard({
  liveStage,
  liveSteps,
}: {
  liveStage?: string
  liveSteps?: Array<{ step_id: string; tool: string; status: string }>
}) {
  const { devMode } = useDeveloperMode()
  const [elapsed, setElapsed] = useState(0)

  useEffect(() => {
    const timer = window.setInterval(() => {
      setElapsed((s) => s + 1)
    }, 1000)
    return () => window.clearInterval(timer)
  }, [])

  const stageHint =
    liveStage === 'planning'
      ? '正在规划执行计划…'
      : liveStage === 'executing'
        ? '正在调度工具与沙箱执行…'
        : liveStage === 'summarizing'
          ? '正在整理事实与收口结论…'
          : liveStage ||
            (elapsed < 3
              ? '正在规划执行计划…'
              : elapsed < 10
                ? '正在调度工具与沙箱执行…'
                : '正在整理事实与收口结论…')

  return (
    <div className='me-auto flex max-w-xl flex-col gap-2 rounded-xl border bg-muted/30 px-3.5 py-2.5 text-xs'>
      <div className='flex items-center gap-3'>
        <Loader2 className='size-4 shrink-0 animate-spin text-primary' />
        <div className='space-y-0.5'>
          <p className='font-medium text-foreground'>JAgent 执行中…</p>
          <p className='text-[11px] text-muted-foreground'>
            {stageHint}（已耗时 {elapsed}s）
          </p>
        </div>
      </div>
      {liveSteps && liveSteps.length > 0 ? (
        <div className='flex flex-wrap gap-1.5 border-t pt-2'>
          {liveSteps.map((s, idx) => (
            <Badge
              key={s.step_id}
              variant={s.status === 'failed' ? 'destructive' : 'secondary'}
              className='font-mono text-[10px]'
            >
              {s.status === 'running' ? '⟳' : s.status === 'ok' ? '✓' : '✗'}{' '}
              {devMode ? s.step_id : `第${idx + 1}步`} {s.tool}
            </Badge>
          ))}
        </div>
      ) : null}
    </div>
  )
}

function jobDotClass(status: string): string {
  if (status === 'running') return 'bg-sky-500 animate-pulse'
  if (status === 'waiting_human' || status === 'needs_input')
    return 'bg-amber-500'
  if (status === 'completed') return 'bg-emerald-500'
  if (status === 'failed' || status === 'blocked') return 'bg-destructive'
  return 'bg-muted-foreground/50'
}

export function ChatHome() {
  const queryClient = useQueryClient()
  const [sessionId, setSessionId] = useState(() => readSessionFromUrl())
  const [sessionFilter, setSessionFilter] = useState('')
  const [kindFilter, setKindFilter] = useState<SessionKindFilter>('all')
  const [trackerOpen, setTrackerOpen] = useState(true)
  const [messages, setMessages] = useState<UiMessage[]>([])
  const [input, setInput] = useState(() => {
    try {
      const prefill = window.sessionStorage.getItem('jagent_prefill_prompt')
      if (prefill) {
        window.sessionStorage.removeItem('jagent_prefill_prompt')
        return prefill
      }
    } catch {
      // ignore storage errors
    }
    return ''
  })
  const [busy, setBusy] = useState(false)
  const [cancelling, setCancelling] = useState(false)
  const [decidingJobId, setDecidingJobId] = useState('')
  const [lastInput, setLastInput] = useState('')
  const [pending, setPending] = useState<ChatReply | null>(null)
  const [gate, setGate] = useState<{
    runId: string
    what: string
    expiresAt?: number
  } | null>(null)
  const [decidingRunId, setDecidingRunId] = useState('')
  const [lastRunId, setLastRunId] = useState('')
  const [jobClarify, setJobClarify] = useState('')
  const [liveStage, setLiveStage] = useState('')
  const [liveSteps, setLiveSteps] = useState<
    Array<{ step_id: string; tool: string; status: string }>
  >([])
  const [streamingText, setStreamingText] = useState('')
  const [liveEvent, setLiveEvent] = useState<{
    jobId: string
    label: string
  } | null>(null)
  const bottomRef = useRef<HTMLDivElement>(null)
  const streamAbortRef = useRef<AbortController | null>(null)

  useEffect(() => {
    return () => {
      streamAbortRef.current?.abort()
      streamAbortRef.current = null
    }
  }, [])

  useEffect(() => {
    bottomRef.current?.scrollIntoView({ block: 'end' })
  }, [messages.length, busy, pending, gate, sessionId])

  const sessionsQuery = useQuery({
    queryKey: ['sessions'],
    queryFn: () => api.listSessions(),
    refetchInterval: 10000,
  })

  const jobsQuery = useQuery({
    queryKey: ['jobs'],
    queryFn: () => api.listJobs(30),
    refetchInterval: 10000,
  })

  const explicitJobId = sessionId.startsWith('job:') ? sessionId.slice(4) : ''
  const activeJobId =
    explicitJobId ||
    jobsQuery.data?.jobs.find(
      (j) => j.parent_session_id === sessionId && !j.terminal
    )?.job_id ||
    ''

  const jobDetailQuery = useQuery({
    queryKey: ['job', activeJobId],
    queryFn: () => api.getJob(activeJobId),
    enabled: Boolean(activeJobId),
    refetchInterval: (q) => (q.state.data?.terminal ? false : 3000),
  })

  const activeJob: JobView | undefined =
    jobDetailQuery.data ??
    jobsQuery.data?.jobs.find((j) => j.job_id === activeJobId)

  async function loadSessionMessages(sid: string) {
    const seq = ++sessionLoadToken
    try {
      const page = await api.sessionMessages(sid)
      if (sessionLoadToken !== seq) return
      setMessages(
        page.messages.map((m, idx) => ({
          id: `hist-${sid}-${m.seq}-${idx}`,
          role: m.role === 'user' ? 'you' : 'agent',
          text: m.text || (m.facts ? '本次只有事实块，模型没有给出解读。' : ''),
          facts: m.facts || undefined,
          documents: m.documents?.length ? m.documents : undefined,
          at: m.at,
        }))
      )
    } catch (error) {
      if (sessionLoadToken === seq) {
        toast.error(friendlyErrorMessage(error))
      }
    }
  }

  useEffect(() => {
    if (!activeJobId || activeJob?.terminal) {
      return
    }
    const es = new EventSource(api.jobStreamUrl(activeJobId, 0))
    const handleEvent = (ev: MessageEvent<string>) => {
      let typeName = ev.type
      try {
        const parsed = JSON.parse(ev.data) as { type?: string }
        if (parsed.type) typeName = parsed.type
      } catch {
        // keep event name
      }
      setLiveEvent({ jobId: activeJobId, label: typeName })
      void queryClient.invalidateQueries({ queryKey: ['job', activeJobId] })
      void queryClient.invalidateQueries({ queryKey: ['jobs'] })
      void queryClient.invalidateQueries({ queryKey: ['sessions'] })
      if (typeName === 'job.finished') {
        void loadSessionMessages(sessionId || `job:${activeJobId}`)
        es.close()
      }
    }

    for (const eventName of JOB_STREAM_EVENTS) {
      es.addEventListener(eventName, handleEvent as EventListener)
    }
    es.onerror = () => {
      es.close()
    }
    return () => {
      es.close()
    }
  }, [activeJobId, activeJob?.terminal, queryClient, sessionId])

  const liveEventLabel =
    liveEvent && liveEvent.jobId === activeJobId && !activeJob?.terminal
      ? liveEvent.label
      : ''

  const sessionLastRun = useMemo(() => {
    if (!sessionId || !sessionsQuery.data) return ''
    return (
      sessionsQuery.data.sessions.find((s) => s.session_id === sessionId)
        ?.last_run_id ?? ''
    )
  }, [sessionId, sessionsQuery.data])

  const jobLatestRunId =
    activeJob && activeJob.epochs.length > 0
      ? activeJob.epochs[activeJob.epochs.length - 1].epoch_run_id
      : ''
  const activeRunId = lastRunId || jobLatestRunId || sessionLastRun

  const runQuery = useQuery({
    queryKey: ['chat-run', activeRunId],
    queryFn: () => api.getRun(activeRunId),
    enabled: Boolean(activeRunId),
    refetchInterval: (query) => {
      if (query.state.status === 'error') return false
      const st = query.state.data?.status
      return st === 'running' || st === 'waiting_human' || !st ? 2000 : false
    },
  })

  const consoleQuery = useQuery({
    queryKey: ['chat-console', activeRunId],
    queryFn: () => api.consoleView(activeRunId),
    enabled: Boolean(activeRunId),
    retry: false,
    refetchInterval: (query) => {
      if (query.state.status === 'error') return false
      const st = query.state.data?.loop.status
      return st === 'running' || st === 'waiting_human' || !st ? 2000 : false
    },
  })

  useEffect(() => {
    const initial = readSessionFromUrl()
    if (!initial) return
    const seq = ++sessionLoadToken
    let cancelled = false
    void api
      .sessionMessages(initial)
      .then((page) => {
        if (cancelled || sessionLoadToken !== seq) return
        setMessages(
          page.messages.map((m, idx) => ({
            id: `hist-${initial}-${m.seq}-${idx}`,
            role: m.role === 'user' ? 'you' : 'agent',
            text: m.text || (m.facts ? '本次只有事实块，模型没有给出解读。' : ''),
            facts: m.facts || undefined,
            documents: m.documents?.length ? m.documents : undefined,
            at: m.at,
          }))
        )
      })
      .catch((error) => {
        if (!cancelled && sessionLoadToken === seq) {
          toast.error(friendlyErrorMessage(error))
        }
      })
    return () => {
      cancelled = true
    }
  }, [])

  function applyReply(reply: ChatReply) {
    const facts = reply.delivery?.facts?.trim()
    const text =
      reply.delivery?.interpretation?.trim() || reply.message?.trim() || ''
    const documents = reply.delivery?.documents
    if (facts || text || documents?.length) {
      setMessages((current) => [
        ...current,
        {
          id: `agent-${Date.now()}`,
          role: 'agent',
          text: text || '本次只有事实块，模型没有给出解读。',
          facts: facts || undefined,
          documents: documents?.length ? documents : undefined,
          at: Date.now() / 1000,
        },
      ])
    }
    if (reply.run_id) setLastRunId(reply.run_id)
    if (reply.status === 'needs_input') setPending(reply)
    if (reply.approval && reply.run_id) {
      setGate({
        runId: reply.run_id,
        what: reply.approval.what,
        expiresAt: reply.approval.expires_at,
      })
    } else {
      setGate(null)
    }
  }

  async function selectSession(session: SessionSummary) {
    if (busy) return
    setSessionId(session.session_id)
    writeSessionToUrl(session.session_id)
    setPending(null)
    setGate(null)
    setJobClarify('')
    setLastInput('')
    setLastRunId(session.last_run_id ?? '')
    await loadSessionMessages(session.session_id)
  }

  async function send(
    raw: string,
    answers?: Record<string, string>,
    label?: string
  ) {
    const text = raw.trim()
    if (!text || busy) return

    setBusy(true)
    setPending(null)
    setLiveStage('')
    setLiveSteps([])
    setStreamingText('')
    setMessages((current) => [
      ...current,
      {
        id: `you-${Date.now()}`,
        role: 'you',
        text: label ?? text,
        at: Date.now() / 1000,
      },
    ])
    setInput('')
    setLastInput(text)
    try {
      let sid = sessionId
      if (!sid) {
        const created = await api.createSession()
        sid = created.session_id
        setSessionId(sid)
        writeSessionToUrl(sid)
      }
      let replied = false
      streamAbortRef.current?.abort()
      const controller = new AbortController()
      streamAbortRef.current = controller
      await api.chatStream(
        text,
        answers,
        sid,
        {
          onJobStarted: () => {
            setLiveStage('正在分阶段推进多轮任务…')
            void queryClient.invalidateQueries({ queryKey: ['jobs'] })
          },
          onEpoch: (ev) => {
            setLiveSteps([])
            setLiveStage(`第 ${ev.epoch} 阶段推进中`)
            if (ev.run_id) setLastRunId(ev.run_id)
          },
          onStage: (ev) => {
            setLiveStage(ev.stage)
            if (ev.run_id) setLastRunId(ev.run_id)
          },
        onStep: (ev) => {
          if (ev.run_id) setLastRunId(ev.run_id)
          setLiveSteps((prev) => {
            const next = prev.filter((item) => item.step_id !== ev.step_id)
            next.push({
              step_id: ev.step_id,
              tool: ev.tool,
              status: ev.status,
            })
            return next
          })
        },
        onDelta: (chunk) => {
          setStreamingText((prev) => prev + chunk)
        },
        onReply: (reply) => {
          replied = true
          setStreamingText('')
          setLiveStage('')
          setLiveSteps([])
          applyReply(reply)
          if (reply.mode === 'multi') {
            void queryClient.invalidateQueries({ queryKey: ['jobs'] })
          }
        },
      },
      {
        mode: answers ? 'single' : 'auto',
        signal: controller.signal,
      })
      if (!replied) {
        setStreamingText('')
      }
      void queryClient.invalidateQueries({ queryKey: ['sessions'] })
    } catch (error) {
      if (!(error instanceof DOMException && error.name === 'AbortError')) {
        toast.error(friendlyErrorMessage(error))
      }
    } finally {
      streamAbortRef.current = null
      setBusy(false)
      setLiveStage('')
      setLiveSteps([])
      setStreamingText('')
    }
  }

  async function cancelActiveRun() {
    if (cancelling) return
    setCancelling(true)
    streamAbortRef.current?.abort()
    try {
      if (activeJob && !activeJob.terminal) {
        await api.cancelJob(activeJob.job_id, 'user cancelled from workbench')
        void queryClient.invalidateQueries({ queryKey: ['job', activeJob.job_id] })
        void queryClient.invalidateQueries({ queryKey: ['jobs'] })
        toast.success('已发送多轮任务停止请求')
        return
      }
      const st = runQuery.data?.status
      const targetId =
        st === 'running' || st === 'waiting_human'
          ? activeRunId
          : busy && lastRunId
            ? lastRunId
            : ''
      if (!targetId) {
        toast.info('当前没有可停止的运行')
        return
      }
      await api.cancel(targetId, 'user cancelled from workbench')
      setLastRunId(targetId)
      toast.success('已发送停止请求')
    } catch (error) {
      toast.error(friendlyErrorMessage(error))
    } finally {
      setCancelling(false)
    }
  }

  function decide(value: 'approve' | 'reject') {
    if (!effectiveGate) return
    const targetRunId = effectiveGate.runId
    setDecidingRunId(targetRunId)
    setGate(null)
    setBusy(true)
    toast.info(value === 'approve' ? '已批准，正在继续执行…' : '已提交拒绝…')
    window.setTimeout(() => {
      void queryClient.invalidateQueries({ queryKey: ['chat-run', targetRunId] })
      void queryClient.invalidateQueries({ queryKey: ['chat-console', targetRunId] })
    }, 600)
    api
      .decide(targetRunId, value)
      .then((reply) => {
        applyReply(reply)
      })
      .catch((error) => toast.error(friendlyErrorMessage(error)))
      .finally(() => {
        setBusy(false)
        setDecidingRunId('')
      })
  }

  async function submitJobDecision(decision: 'approve' | 'reject') {
    if (!activeJob) return
    const targetJobId = activeJob.job_id
    setBusy(true)
    setDecidingJobId(targetJobId)
    try {
      await api.decideJob(targetJobId, decision)
      toast.success(decision === 'approve' ? '已批准并继续' : '已拒绝')
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: ['job', targetJobId] }),
        queryClient.invalidateQueries({ queryKey: ['jobs'] }),
        queryClient.invalidateQueries({ queryKey: ['chat-run', activeRunId] }),
        queryClient.invalidateQueries({ queryKey: ['chat-console', activeRunId] }),
      ])
      window.setTimeout(() => {
        void queryClient.invalidateQueries({ queryKey: ['job', targetJobId] })
        void queryClient.invalidateQueries({ queryKey: ['jobs'] })
        void queryClient.invalidateQueries({ queryKey: ['chat-run', activeRunId] })
        void queryClient.invalidateQueries({ queryKey: ['chat-console', activeRunId] })
      }, 600)
    } catch (error) {
      toast.error(friendlyErrorMessage(error))
    } finally {
      setBusy(false)
      setDecidingJobId('')
    }
  }

  async function submitJobClarify() {
    if (!activeJob || !jobClarify.trim()) return
    setBusy(true)
    try {
      await api.answerJob(activeJob.job_id, jobClarify.trim())
      setJobClarify('')
      void queryClient.invalidateQueries({ queryKey: ['job', activeJob.job_id] })
      toast.success('已提交澄清')
    } catch (error) {
      toast.error(friendlyErrorMessage(error))
    } finally {
      setBusy(false)
    }
  }

  function reset() {
    sessionLoadToken += 1
    streamAbortRef.current?.abort()
    streamAbortRef.current = null
    setSessionId('')
    writeSessionToUrl('')
    setMessages([])
    setPending(null)
    setGate(null)
    setLastRunId('')
    setInput('')
    setJobClarify('')
    setLastInput('')
    setLiveEvent(null)
  }

  const jobMap = useMemo(() => {
    const map = new Map<string, JobView>()
    for (const j of jobsQuery.data?.jobs ?? []) {
      map.set(`job:${j.job_id}`, j)
    }
    return map
  }, [jobsQuery.data])

  const mergedSessions = useMemo(() => {
    const base = sessionsQuery.data?.sessions ?? []
    const existing = new Set(base.map((s) => s.session_id))
    const extras: SessionSummary[] = []
    for (const j of jobsQuery.data?.jobs ?? []) {
      if (j.parent_session_id) continue
      const sid = `job:${j.job_id}`
      if (!existing.has(sid)) {
        const ts = jobsQuery.dataUpdatedAt
          ? jobsQuery.dataUpdatedAt / 1000
          : 0
        extras.push({
          session_id: sid,
          title: j.goal,
          turns: j.epochs_used,
          runs: j.epochs.length,
          last_run_id:
            j.epochs.length > 0
              ? j.epochs[j.epochs.length - 1].epoch_run_id
              : '',
          first_at: ts,
          last_at: ts,
        })
      }
    }
    return [...extras, ...base]
  }, [sessionsQuery.data, jobsQuery.data, jobsQuery.dataUpdatedAt])

  const filteredSessions = useMemo(() => {
    const q = sessionFilter.trim().toLowerCase()
    return mergedSessions.filter((s) => {
      const isJob = s.session_id.startsWith('job:')
      if (kindFilter === 'chat' && isJob) return false
      if (kindFilter === 'job' && !isJob) return false
      if (!q) return true
      return (
        s.title.toLowerCase().includes(q) ||
        s.session_id.toLowerCase().includes(q)
      )
    })
  }, [mergedSessions, sessionFilter, kindFilter])

  const isRunning =
    busy ||
    runQuery.data?.status === 'running' ||
    Boolean(activeJob && !activeJob.terminal)
  const effectiveGate =
    gate && gate.runId !== decidingRunId
      ? gate
      : !activeJob &&
          runQuery.data?.status === 'waiting_human' &&
          runQuery.data.approval &&
          activeRunId &&
          activeRunId !== decidingRunId
        ? {
            runId: activeRunId,
            what: runQuery.data.approval.what || '需确认后继续执行',
            expiresAt: runQuery.data.approval.expires_at,
          }
        : null
  const approvalMeta = effectiveGate ? describeApproval(effectiveGate.what) : null
  const { devMode } = useDeveloperMode()
  const wsHint = activeJob?.workspace_rel || workspaceHintOf(sessionId)
  const currentSessionTitle = useMemo(() => {
    if (activeJob?.goal) return activeJob.goal
    const matched = mergedSessions.find((s) => s.session_id === sessionId)
    return matched?.title || ''
  }, [activeJob, mergedSessions, sessionId])

  return (
    <>
      <AppHeader />
      <Main fixed fluid className='flex min-h-0 flex-1 flex-col gap-2 px-3 py-2'>
        <div
          className={cn(
            'grid min-h-0 flex-1 gap-1.5',
            trackerOpen
              ? 'lg:grid-cols-[216px_minmax(0,1fr)_300px] xl:grid-cols-[224px_minmax(0,1fr)_320px]'
              : 'lg:grid-cols-[216px_minmax(0,1fr)] xl:grid-cols-[224px_minmax(0,1fr)]'
          )}
        >
          {/* 左栏：会话与多轮任务列表 */}
          <Card className='hidden min-h-0 flex-col py-0 lg:flex'>
            <CardHeader className='flex! shrink-0 flex-row items-center justify-between border-b px-3 py-2.5'>
              <CardTitle className='text-sm font-semibold'>会话</CardTitle>
              <Button
                variant='ghost'
                size='sm'
                onClick={reset}
                disabled={busy}
                className='h-7 px-2 text-xs'
              >
                <Plus className='size-3.5' />
                新对话
              </Button>
            </CardHeader>
            <div className='shrink-0 space-y-2 border-b p-2'>
              <div className='relative'>
                <Search className='absolute top-2 left-2 size-3.5 text-muted-foreground' />
                <Input
                  value={sessionFilter}
                  onChange={(e) => setSessionFilter(e.target.value)}
                  placeholder='搜索会话或任务…'
                  className='h-7 pl-7 text-xs'
                />
              </div>
              <div className='grid grid-cols-3 gap-1 rounded-md bg-muted/60 p-0.5'>
                {(
                  [
                    ['all', '全部'],
                    ['chat', '对话'],
                    ['job', '多轮'],
                  ] as const
                ).map(([value, label]) => (
                  <button
                    key={value}
                    type='button'
                    onClick={() => setKindFilter(value)}
                    className={cn(
                      'rounded py-1 text-[11px] font-medium transition-colors',
                      kindFilter === value
                        ? 'bg-background text-foreground shadow-xs'
                        : 'text-muted-foreground hover:text-foreground'
                    )}
                  >
                    {label}
                  </button>
                ))}
              </div>
            </div>
            <CardContent className='min-h-0 flex-1 space-y-1 overflow-y-auto p-2'>
              {filteredSessions.length === 0 ? (
                <p className='px-2 py-6 text-center text-xs text-muted-foreground'>
                  {sessionFilter ? '没有匹配的会话' : '暂无历史会话'}
                </p>
              ) : (
                filteredSessions.map((s) => {
                  const active = s.session_id === sessionId
                  const isJob = s.session_id.startsWith('job:')
                  const jobInfo = isJob ? jobMap.get(s.session_id) : undefined
                  return (
                    <button
                      key={s.session_id}
                      type='button'
                      disabled={busy}
                      onClick={() => void selectSession(s)}
                      className={cn(
                        'flex w-full flex-col gap-1 rounded-md px-2.5 py-2 text-left transition-colors',
                        active
                          ? 'bg-accent text-accent-foreground'
                          : 'hover:bg-muted/60'
                      )}
                    >
                      <div className='flex items-center justify-between gap-1.5'>
                        <div className='flex min-w-0 items-center gap-1.5'>
                          {isJob ? (
                            <Layers className='size-3.5 shrink-0 text-primary' />
                          ) : (
                            <MessageSquare className='size-3.5 shrink-0 text-muted-foreground' />
                          )}
                          <span className='truncate text-xs font-medium'>
                            {s.title || (isJob ? '多轮任务' : '未命名对话')}
                          </span>
                        </div>
                        {jobInfo ? (
                          <span
                            className={cn(
                              'size-2 shrink-0 rounded-full',
                              jobDotClass(jobInfo.status)
                            )}
                            title={jobInfo.status}
                          />
                        ) : null}
                      </div>
                      <div className='flex items-center justify-between gap-2 text-[11px] text-muted-foreground'>
                        <span>{formatTime(s.last_at)}</span>
                        {isJob ? (
                          <Badge
                            variant='outline'
                            className='h-4 px-1 text-[10px]'
                          >
                            多轮
                          </Badge>
                        ) : null}
                      </div>
                    </button>
                  )
                })
              )}
            </CardContent>
          </Card>

          {/* 中栏：统一工作台对话流 */}
          <Card className='flex min-h-0 flex-col'>
            <CardHeader className='shrink-0 flex-row items-center justify-between gap-2 border-b py-3'>
              <div className='flex min-w-0 flex-wrap items-center gap-2'>
                <CardTitle className='truncate text-base'>
                  {currentSessionTitle || '工作台'}
                </CardTitle>
                {devMode && sessionId ? (
                  <Badge variant='outline' className='font-mono text-[11px]'>
                    {sessionId}
                  </Badge>
                ) : null}
                {devMode && wsHint ? (
                  <button
                    type='button'
                    onClick={() => {
                      void navigator.clipboard.writeText(wsHint)
                      toast.success(`已复制工作区路径：${wsHint}`)
                    }}
                    className='hidden items-center gap-1 rounded-md border bg-muted/40 px-2 py-0.5 font-mono text-[11px] text-muted-foreground hover:text-foreground sm:inline-flex'
                    title='点击复制当前会话共享工作区路径'
                  >
                    <FolderOpen className='size-3' />
                    {wsHint}
                  </button>
                ) : null}
              </div>
              <div className='flex items-center gap-1'>
                {sessionId ? (
                  <Button
                    variant='ghost'
                    size='sm'
                    className='h-7 gap-1 px-2 text-xs text-muted-foreground'
                    title='复制内部追踪 ID 与工作区路径，便于开发者排障'
                    onClick={() => {
                      const info = [
                        `session_id: ${sessionId}`,
                        activeRunId ? `run_id: ${activeRunId}` : '',
                        wsHint ? `workspace: ${wsHint}` : '',
                      ]
                        .filter(Boolean)
                        .join('\n')
                      void navigator.clipboard.writeText(info)
                      toast.success('已复制调试追踪信息')
                    }}
                  >
                    <Copy className='size-3.5' />
                    <span className='hidden xl:inline'>调试ID</span>
                  </Button>
                ) : null}
                <Button
                  variant='ghost'
                  size='sm'
                  onClick={reset}
                  disabled={busy}
                  className='lg:hidden'
                >
                  <Plus className='size-4' />
                  新对话
                </Button>
                <Button
                  variant='ghost'
                  size='sm'
                  onClick={() => setTrackerOpen((v) => !v)}
                  className='hidden h-7 gap-1 px-2 text-xs text-muted-foreground lg:inline-flex'
                >
                  {trackerOpen ? (
                    <>
                      <PanelRightClose className='size-3.5' />
                      收起追踪
                    </>
                  ) : (
                    <>
                      <PanelRightOpen className='size-3.5' />
                      展开追踪
                    </>
                  )}
                </Button>
              </div>
            </CardHeader>

            <CardContent className='flex min-h-0 flex-1 flex-col gap-3 pt-4'>
              <div className='min-h-0 flex-1 overflow-y-auto pe-1'>
                <div className='w-full space-y-4 px-1'>
                  {activeJob ? (
                    <div className='space-y-3 rounded-xl border bg-muted/20 p-4'>
                      <div className='flex flex-wrap items-start justify-between gap-2'>
                        <div className='space-y-1'>
                          <div className='flex flex-wrap items-center gap-2'>
                            <Badge variant='secondary' className='gap-1 text-[11px]'>
                              <Layers className='size-3' />
                              多轮任务
                            </Badge>
                            <StatusBadge status={activeJob.status} />
                            <span className='font-mono text-xs text-muted-foreground'>
                              Epoch {activeJob.epochs_used}/{activeJob.max_epochs}
                            </span>
                            {liveEventLabel ? (
                              <span className='inline-flex items-center gap-1 rounded bg-sky-500/10 px-1.5 py-0.5 font-mono text-[10px] text-sky-600 dark:text-sky-400'>
                                <Activity className='size-3' />
                                {liveEventLabel}
                              </span>
                            ) : null}
                          </div>
                          <p className='text-sm font-medium'>{activeJob.goal}</p>
                          {activeJob.reason ? (
                            <p className='text-xs text-muted-foreground'>
                              {activeJob.reason}
                            </p>
                          ) : null}
                        </div>
                        {!activeJob.terminal ? (
                          <Button
                            size='sm'
                            variant='outline'
                            onClick={() => void cancelActiveRun()}
                            disabled={cancelling}
                          >
                            <Square className='size-3.5' />
                            停止任务
                          </Button>
                        ) : null}
                      </div>

                      {activeJob.epochs.length > 0 ? (
                        <div className='space-y-1.5'>
                          {activeJob.epochs.map((ep) => (
                            <div
                              key={ep.epoch}
                              className='flex flex-wrap items-center justify-between gap-2 rounded-md border bg-background px-2.5 py-1.5 text-xs'
                            >
                              <div className='flex min-w-0 flex-1 items-center gap-2'>
                                <Badge variant='outline' className='font-mono text-[10px]'>
                                  E{ep.epoch}
                                </Badge>
                                {ep.decision ? (
                                  <Badge variant='secondary' className='text-[10px]'>
                                    {ep.decision}
                                  </Badge>
                                ) : null}
                                <span className='truncate text-muted-foreground'>
                                  {ep.checkpoint?.summary?.conclusion ||
                                    ep.reason ||
                                    '执行中…'}
                                </span>
                              </div>
                              <div className='flex items-center gap-2'>
                                <button
                                  type='button'
                                  onClick={() => setLastRunId(ep.epoch_run_id)}
                                  className='text-[11px] text-primary hover:underline'
                                >
                                  追踪
                                </button>
                                <Link
                                  to='/runs/$runId'
                                  params={{ runId: ep.epoch_run_id }}
                                  className='font-mono text-[11px] text-muted-foreground hover:underline'
                                >
                                  详情
                                </Link>
                              </div>
                            </div>
                          ))}
                        </div>
                      ) : null}

                      {activeJob.status === 'waiting_human' &&
                      activeJob.waiting_kind !== 'clarify' &&
                      decidingJobId !== activeJob.job_id ? (
                        <div className='flex flex-wrap items-center justify-between gap-2 rounded-lg border border-amber-300 bg-amber-50/70 p-2.5 dark:border-amber-900 dark:bg-amber-950/30'>
                          <span className='text-xs font-medium'>
                            当前 Epoch 包含不可逆操作，等待人工审批后继续推进
                          </span>
                          <div className='flex gap-2'>
                            <Button
                              size='sm'
                              onClick={() => void submitJobDecision('approve')}
                              disabled={busy}
                            >
                              批准并继续
                            </Button>
                            <Button
                              size='sm'
                              variant='outline'
                              onClick={() => void submitJobDecision('reject')}
                              disabled={busy}
                            >
                              拒绝
                            </Button>
                          </div>
                        </div>
                      ) : null}

                      {activeJob.status === 'needs_input' ||
                      (activeJob.status === 'waiting_human' &&
                        activeJob.waiting_kind === 'clarify') ? (
                        <div className='flex gap-2'>
                          <Input
                            value={jobClarify}
                            onChange={(e) => setJobClarify(e.target.value)}
                            placeholder='补充澄清信息以继续多轮任务…'
                            className='h-8 text-xs'
                          />
                          <Button
                            size='sm'
                            onClick={() => void submitJobClarify()}
                            disabled={busy || !jobClarify.trim()}
                          >
                            提交澄清
                          </Button>
                        </div>
                      ) : null}
                    </div>
                  ) : null}

                  {messages.length === 0 && !activeJob ? (
                    <div className='space-y-6 py-10 text-center'>
                      <div className='space-y-1'>
                        <p className='text-base font-semibold'>
                          统一智能体工作台
                        </p>
                        <p className='text-sm text-muted-foreground'>
                          既可单轮快速问答与检索，也可在下方切换「多轮任务」让 Agent 自主分阶段推进并在同一工作区续聊。
                        </p>
                      </div>
                      <div className='mx-auto grid max-w-2xl gap-4 text-left md:grid-cols-2'>
                        <div className='space-y-2 rounded-xl border p-3.5'>
                          <div className='flex items-center gap-1.5 text-xs font-semibold text-muted-foreground'>
                            <MessageSquare className='size-3.5' />
                            单轮快速示例
                          </div>
                          <div className='space-y-1.5'>
                            {CHAT_EXAMPLES.map((example) => (
                              <Button
                                key={example}
                                variant='outline'
                                size='sm'
                                className='h-auto w-full justify-start py-2 text-left whitespace-normal'
                                onClick={() => void send(example)}
                                disabled={busy}
                              >
                                <Sparkles className='size-3.5 shrink-0' />
                                <span className='text-xs'>{example}</span>
                              </Button>
                            ))}
                          </div>
                        </div>
                        <div className='space-y-2 rounded-xl border p-3.5'>
                          <div className='flex items-center gap-1.5 text-xs font-semibold text-muted-foreground'>
                            <Layers className='size-3.5' />
                            多轮复杂任务示例
                          </div>
                          <div className='space-y-1.5'>
                            {JOB_EXAMPLES.map((example) => (
                              <Button
                                key={example}
                                variant='outline'
                                size='sm'
                                className='h-auto w-full justify-start py-2 text-left whitespace-normal'
                                onClick={() => void send(example)}
                                disabled={busy}
                              >
                                <Layers className='size-3.5 shrink-0 text-primary' />
                                <span className='text-xs'>{example}</span>
                              </Button>
                            ))}
                          </div>
                        </div>
                      </div>
                    </div>
                  ) : (
                    messages.map((message) => (
                      <div
                        key={message.id}
                        className={
                          message.role === 'you'
                            ? 'ms-auto max-w-[82%] rounded-xl border bg-muted px-3.5 py-2.5'
                            : 'me-auto w-full max-w-[95%] space-y-2'
                        }
                      >
                        {message.role === 'you' ? (
                          <p className='text-sm leading-6 whitespace-pre-wrap'>
                            {message.text}
                          </p>
                        ) : (
                          <>
                            <MarkdownContent content={message.text} />
                            {message.documents?.length ? (
                              <DeliveryDocuments documents={message.documents} />
                            ) : null}
                            <div className='flex flex-wrap items-center justify-between gap-2 pt-0.5'>
                              <CopyMarkdownButton text={message.text} />
                            </div>
                            {message.facts ? (
                              <FactsList facts={message.facts} />
                            ) : null}
                          </>
                        )}
                      </div>
                    ))
                  )}

                  {streamingText ? (
                    <div className='me-auto w-full max-w-[95%] space-y-2'>
                      <MarkdownContent content={streamingText} />
                    </div>
                  ) : null}

                  {busy && !streamingText ? (
                    <PendingReplyCard
                      liveStage={liveStage}
                      liveSteps={liveSteps}
                    />
                  ) : null}
                  <div ref={bottomRef} />
                </div>
              </div>

              {pending?.choices?.length ? (
                <div className='mx-auto flex w-full max-w-4xl shrink-0 flex-wrap gap-2 border-t pt-3'>
                  {pending.choices.map((choice) => (
                    <Button
                      key={choice.value}
                      variant='outline'
                      size='sm'
                      onClick={() =>
                        void send(
                          lastInput || choice.label || choice.value,
                          { [pending?.slot ?? '']: choice.value },
                          choice.value
                        )
                      }
                      disabled={busy}
                    >
                      {choice.label}
                    </Button>
                  ))}
                </div>
              ) : null}

              {effectiveGate && approvalMeta ? (
                <div className='mx-auto w-full max-w-4xl shrink-0 space-y-2 rounded-lg border border-amber-300 bg-amber-50/60 p-3 dark:border-amber-900 dark:bg-amber-950/30'>
                  <div className='flex items-center justify-between gap-2'>
                    <div className='flex items-center gap-1.5 text-sm font-semibold'>
                      <ShieldAlert className='size-4 text-amber-600 dark:text-amber-400' />
                      <span>{approvalMeta.title}</span>
                    </div>
                    <div className='flex items-center gap-2'>
                      <ApprovalCountdown
                        expiresAt={effectiveGate.expiresAt}
                        onExpire={() => {
                          setGate(null)
                          void queryClient.invalidateQueries({
                            queryKey: ['chat-run', effectiveGate.runId],
                          })
                          void queryClient.invalidateQueries({
                            queryKey: ['chat-console', effectiveGate.runId],
                          })
                        }}
                      />
                      <Badge variant='outline' className='text-[10px]'>
                        需确认
                      </Badge>
                    </div>
                  </div>
                  <p className='text-xs text-muted-foreground'>
                    {approvalMeta.risk}
                  </p>
                  <pre className='max-h-36 overflow-auto rounded-md border bg-background/80 p-2 font-mono text-xs whitespace-pre-wrap'>
                    {effectiveGate.what}
                  </pre>
                  <div className='flex gap-2'>
                    <Button
                      size='sm'
                      onClick={() => decide('approve')}
                      disabled={busy}
                    >
                      批准并继续
                    </Button>
                    <Button
                      variant='outline'
                      size='sm'
                      onClick={() => decide('reject')}
                      disabled={busy}
                    >
                      拒绝
                    </Button>
                  </div>
                </div>
              ) : null}

              <div className='mx-auto w-full max-w-4xl shrink-0 space-y-2 border-t pt-3'>
                {sessionId.startsWith('job:') ? (
                  <div className='text-[11px] text-muted-foreground'>
                    当前在任务工作区续聊，可直接读取该任务产物
                  </div>
                ) : null}

                <div className='flex items-end gap-2'>
                  <Textarea
                    rows={2}
                    value={input}
                    placeholder='输入你的目标或问题：系统会自动判断单步直答或分阶段推进…（Enter 发送，Shift+Enter 换行）'
                    onChange={(event) => setInput(event.target.value)}
                    onKeyDown={(event) => {
                      if (
                        event.key === 'Enter' &&
                        !event.shiftKey &&
                        !event.nativeEvent.isComposing
                      ) {
                        event.preventDefault()
                        void send(input)
                      }
                    }}
                  />
                  {isRunning ? (
                    <Button
                      variant='destructive'
                      onClick={() => void cancelActiveRun()}
                      disabled={cancelling}
                    >
                      <Square className='size-4' />
                      停止
                    </Button>
                  ) : null}
                  <Button
                    onClick={() => void send(input)}
                    disabled={busy || !input.trim()}
                  >
                    <Send className='size-4' />
                    发送
                  </Button>
                </div>
              </div>
            </CardContent>
          </Card>

          {trackerOpen ? (
            <RunTracker
              runId={activeRunId}
              runData={runQuery.data}
              consoleData={consoleQuery.data}
              activeJob={activeJob}
              onSelectEpochRun={(id) => setLastRunId(id)}
            />
          ) : null}
        </div>
      </Main>
    </>
  )
}
