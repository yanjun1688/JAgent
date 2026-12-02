import { useCallback, useEffect, useRef, useState } from 'react'
import { ApprovalGate } from './components/ApprovalGate'
import { EnvironmentManager } from './components/EnvironmentManager'
import { ExportModal } from './components/ExportModal'
import { KnowledgeMap } from './components/KnowledgeMap'
import { ConclusionPanel } from './components/ConclusionPanel'
import { LogsPanel } from './components/LogsPanel'
import { StandardsLibrary } from './components/StandardsLibrary'
import { VerifyDrawer } from './components/VerifyDrawer'
import { Wizard, wizardDone } from './components/Wizard'
import { CommandDeck } from './console/CommandDeck'
import { ConsoleDrawer } from './console/ConsoleDrawer'
import { ConsoleMain } from './console/ConsoleMain'
import { ConversationScreen } from './console/ConversationScreen'
import { RunLoopRail, RunTopologyRail } from './console/RunRails'
import { Drawer } from './console/Drawer'
import { TopBar, type DrawerKey, type NavKey } from './console/TopBar'
import { useConsole } from './console/useConsole'
import {
  api,
  ApiError,
  type ApprovalView,
  type ChatReply,
  type Decision,
  type FlowTopology,
  type RunView,
  type SessionSummary,
} from './lib/api'
import type { ChatMessage } from './lib/chat'
import { type Tone } from './lib/kernel'

const GREETING =
  '你好，我是 JAgent。告诉我你想测什么，我会拆成步骤去做；遇到不可逆的操作，我会先停下来把命令和参数给你看，等你点头。'

const IDLE_CHIPS = ['跑回归测试', '看一下当前目录里有什么', '帮我评估这个方案的风险']
const TERMINAL_STATUSES = new Set(['completed', 'failed', 'cancelled'])
const MAIN_SESSION = 's_main'

function describeError(error: unknown): string {
  if (error instanceof ApiError) return error.detail
  return '出了点问题，请再试一次。'
}

function fallbackMessage(reply: ChatReply): string {
  if (reply.status === 'needs_input') return '还需要你补充一点信息。'
  if (reply.status === 'waiting_human') return '这一步需要你确认。'
  return '处理好了。'
}

function resultMeta(reply: ChatReply): { text: string; tone: Tone } | null {
  if (!reply.result) return null
  const total = reply.result.steps.length
  const passed = reply.result.steps.filter((step) => step.status === 'passed').length
  const verdict =
    reply.result.verdict === 'completed'
      ? '执行完成'
      : reply.result.verdict === 'failed'
        ? '失败'
        : reply.result.verdict === 'cancelled'
          ? '已取消'
          : reply.result.verdict
  const steps = total > 0 ? ` · ${passed}/${total} 步通过` : ''
  // D-062: execution completion is not semantic success; show the evidence split.
  const verification = reply.result.verification
  const evidence = verification
    ? ` · 合同证据 ${verification.contract} · 仅执行 ${verification.execution_only}`
    : ''
  return {
    text: `${verdict}${steps}${evidence}`,
    tone: reply.result.verdict === 'failed' ? 'bad' : 'ok',
  }
}

export default function App() {
  const [online, setOnline] = useState<boolean | null>(null)
  const [nav, setNav] = useState<NavKey>('conversation')
  const [consoleOpen, setConsoleOpen] = useState(false)
  const [drawer, setDrawer] = useState<DrawerKey | null>(null)
  const [wizardOpen, setWizardOpen] = useState(() => !wizardDone())
  const [activeEnvName, setActiveEnvName] = useState<string | null>(null)
  const [sessionId, setSessionId] = useState(MAIN_SESSION)
  const [sessions, setSessions] = useState<SessionSummary[]>([])
  const [messages, setMessages] = useState<ChatMessage[]>(() => [
    { id: 1, role: 'agent', text: GREETING, at: Date.now(), meta: '从一句话开始' },
  ])
  const [pending, setPending] = useState<ChatReply | null>(null)
  const [busy, setBusy] = useState(false)
  const [notice, setNotice] = useState<string | null>(null)
  const [noticeTone, setNoticeTone] = useState<Tone>('ok')
  const [lastInput, setLastInput] = useState('')
  // 深链：?run=run_xxx 直接打开某次运行（排障/分享截图用；缺省走当前对话）。
  const [runId, setRunId] = useState<string | null>(
    () => new URLSearchParams(window.location.search).get('run'),
  )
  const [run, setRun] = useState<RunView | null>(null)
  const [gate, setGate] = useState<ApprovalView | null>(null)
  const [exportRunId, setExportRunId] = useState<string | null>(null)
  const [topology, setTopology] = useState<FlowTopology | null>(null)
  const [now, setNow] = useState(() => Date.now() / 1000)
  const nextId = useRef(2)
  //: ?run= 深链：等 console view 报出它所属会话后切过去；只切一次。
  const bootRun = useRef<string | null>(runId)
  const { view: consoleView, error: consoleError } = useConsole(runId)

  const pushMessage = useCallback(
    (role: ChatMessage['role'], text: string, extra?: Pick<ChatMessage, 'meta' | 'tone' | 'facts'>) => {
      const clean = text.trim()
      if (!clean) return
      setMessages((current) => [
        ...current,
        { id: nextId.current++, role, text: clean, at: Date.now(), ...extra },
      ])
    },
    [],
  )

  const notify = useCallback((text: string | null, tone: Tone = 'ok') => {
    setNotice(text)
    setNoticeTone(tone)
  }, [])

  const refreshSessions = useCallback(async () => {
    try {
      const page = await api.listSessions()
      setSessions(page.sessions)
    } catch {
      // 任务菜单是次要信息，读不到就保留上一次。
    }
  }, [])

  // 顶栏常显"当前被测目标"（PRD 铁律 6）：名字来自 M1 列表（脱敏视图）。
  const refreshEnvironments = useCallback(async () => {
    try {
      const page = await api.listEnvironments()
      const active = page.environments.find((row) => row.env_id === page.active && row.status === 'ok')
      setActiveEnvName(active ? active.name || active.env_id : null)
    } catch {
      setActiveEnvName(null)
    }
  }, [])

  useEffect(() => {
    let cancelled = false
    const probe = () => {
      api
        .health()
        .then(() => {
          if (!cancelled) setOnline(true)
        })
        .catch(() => {
          if (!cancelled) setOnline(false)
        })
    }
    probe()
    const timer = window.setInterval(probe, 15_000)
    return () => {
      cancelled = true
      window.clearInterval(timer)
    }
  }, [])

  useEffect(() => {
    void refreshSessions()
  }, [refreshSessions])

  useEffect(() => {
    void refreshEnvironments()
  }, [refreshEnvironments])

  useEffect(() => {
    api
      .flowTopology()
      .then(setTopology)
      .catch(() => setTopology(null))
  }, [])

  // 深链 ?run=：console view 带 run 所属会话；只切一次，之后以用户操作为准。
  useEffect(() => {
    const target = consoleView?.session_id
    if (!bootRun.current || !target) return
    bootRun.current = null
    if (target !== sessionId) setSessionId(target)
  }, [consoleView?.session_id, sessionId])

  // 会话历史：刷新/切任务时把对话接回来（只读投影，来自事件流）。
  useEffect(() => {
    let cancelled = false
    const target = sessionId
    api
      .sessionMessages(target)
      .then((page) => {
        if (cancelled) return
        if (page.messages.length === 0) {
          setMessages([
            { id: nextId.current++, role: 'agent', text: GREETING, at: Date.now(), meta: '从一句话开始' },
          ])
          return
        }
        setMessages(
          page.messages.map((message) => ({
            id: nextId.current++,
            role: message.role === 'user' ? ('you' as const) : ('agent' as const),
            text: message.text,
            at: message.at * 1000,
            ...(message.facts ? { facts: message.facts } : {}),
          })),
        )
      })
      .catch(() => {
        // 历史读不到不影响新对话；保留当前消息。
      })
    return () => {
      cancelled = true
    }
  }, [sessionId])

  // Keep the selected run current while it is alive. Terminal runs get one
  // extra read so a late approval/step change is still reflected.
  useEffect(() => {
    if (!runId) {
      setRun(null)
      setGate(null)
      return
    }

    let cancelled = false
    let timer: number | undefined

    const tick = async () => {
      try {
        const view = await api.getRun(runId)
        if (cancelled) return
        setRun(view)
        setGate(view.approval)
        if (!TERMINAL_STATUSES.has(view.status)) {
          timer = window.setTimeout(tick, 1000)
        }
      } catch (error) {
        if (cancelled) return
        if (error instanceof ApiError && error.status === 404) {
          setRun(null)
          setGate(null)
          return
        }
        timer = window.setTimeout(tick, 2000)
      }
    }

    void tick()

    return () => {
      cancelled = true
      if (timer !== undefined) window.clearTimeout(timer)
    }
  }, [runId])

  const live = Boolean(runId) && (!run || !TERMINAL_STATUSES.has(run.status))

  useEffect(() => {
    if (!live) return
    const timer = window.setInterval(() => setNow(Date.now() / 1000), 1000)
    return () => window.clearInterval(timer)
  }, [live])

  const applyReply = useCallback(
    (reply: ChatReply, sentText: string | null) => {
      if (sentText !== null) setLastInput(sentText)

      const meta = resultMeta(reply)
      const tone: Tone =
        meta?.tone ?? (reply.status === 'waiting_human' || reply.status === 'needs_input' ? 'warn' : 'ok')
      const facts = reply.delivery?.facts?.trim() ?? ''
      const interpretation = reply.delivery?.interpretation?.trim() ?? ''
      // 只有事实块、没有解读（模型不可用 / 空草稿 / 指令句）：仍要显示事实。
      const body =
        interpretation ||
        (facts ? '本次只有事实块，模型没有给出解读。' : '') ||
        reply.message?.trim() ||
        fallbackMessage(reply)
      pushMessage('agent', body, {
        ...(meta ? { meta: meta.text } : {}),
        ...(facts ? { facts } : {}),
        tone,
      })

      setPending(reply.status === 'needs_input' ? reply : null)
      if (reply.run_id) {
        if (reply.run_id !== runId) setRun(null)
        setRunId(reply.run_id)
      }
      if (reply.approval) setGate(reply.approval)
      else if (reply.status !== 'waiting_human') setGate(null)

      if (reply.status === 'needs_input') {
        notify('选一个选项，或直接补充一句。', 'warn')
      } else if (reply.status === 'answered') {
        notify(null, 'ok')
      } else {
        notify(null, 'warn')
      }

      void refreshSessions()
    },
    [notify, pushMessage, refreshSessions, runId],
  )

  const send = useCallback(
    async (text: string, answers?: Record<string, string>, choiceLabel?: string) => {
      const trimmed = text.trim()
      if (!trimmed || busy) return

      if (choiceLabel) pushMessage('you', choiceLabel, { meta: '你的选择' })
      else pushMessage('you', trimmed)

      // 从任何页面发消息，都回到对话：回复必须在眼皮底下。
      setNav('conversation')
      setConsoleOpen(false)
      setPending(null)
      setNotice(null)
      setBusy(true)
      try {
        const reply = await api.chat(trimmed, answers, sessionId)
        applyReply(reply, trimmed)
      } catch (error) {
        const detail = describeError(error)
        pushMessage('agent', detail, { tone: 'bad' })
        notify(detail, 'bad')
      } finally {
        setBusy(false)
      }
    },
    [applyReply, busy, notify, pushMessage, sessionId],
  )

  const choose = useCallback(
    (value: string) => {
      if (busy) return
      const slot = pending?.slot?.trim()
      const previous = lastInput.trim()
      // A choice answers the *previous* utterance; that is what the session expects.
      if (!slot || !previous) {
        void send(value)
        return
      }
      void send(previous, { [slot]: value }, value)
    },
    [busy, lastInput, pending, send],
  )

  const decide = useCallback(
    async (decision: Decision, comment: string) => {
      if (!runId || !gate || busy) return
      pushMessage('you', decision === 'approve' ? '批准执行' : '拒绝执行', {
        meta: comment ? `备注：${comment}` : '你的决定',
      })
      setBusy(true)
      try {
        const reply = await api.decide(runId, decision, comment)
        setGate(null)
        applyReply(reply, null)
        const view = await api.getRun(runId).catch(() => null)
        if (view) {
          setRun(view)
          setGate(view.approval)
        }
      } catch (error) {
        const detail = describeError(error)
        pushMessage('agent', detail, { tone: 'bad' })
        notify(detail, 'bad')
      } finally {
        setBusy(false)
      }
    },
    [applyReply, busy, gate, notify, pushMessage, runId],
  )

  const cancelRun = useCallback(async () => {
    if (!runId || busy) return
    pushMessage('you', '取消任务', { meta: '你的决定' })
    setBusy(true)
    try {
      const reply = await api.cancel(runId, '用户取消')
      applyReply(reply, null)
      const view = await api.getRun(runId).catch(() => null)
      if (view) setRun(view)
    } catch (error) {
      const detail = describeError(error)
      pushMessage('agent', detail, { tone: 'bad' })
      notify(detail, 'bad')
    } finally {
      setBusy(false)
    }
  }, [applyReply, busy, notify, pushMessage, runId])

  const resetConversationView = useCallback(() => {
    setMessages([{ id: nextId.current++, role: 'agent', text: GREETING, at: Date.now(), meta: '从一句话开始' }])
    setPending(null)
    setRunId(null)
    setRun(null)
    setGate(null)
    setNotice(null)
    setLastInput('')
  }, [])

  const selectSession = useCallback(
    (id: string) => {
      const target = sessions.find((session) => session.session_id === id)
      if (id === sessionId) {
        // 同一个任务：不重置对话，只把它的最近 run 放回运行台。
        if (target?.last_run_id) {
          setRunId(target.last_run_id)
          setNav('conversation')
          setConsoleOpen(true)
        }
        return
      }
      setSessionId(id)
      resetConversationView()
      // 任务 = 会话：点任务就把该会话最近一次 run 放上运行台（没有 run 则保持空态）。
      if (target?.last_run_id) {
        setRunId(target.last_run_id)
        setNav('conversation')
        setConsoleOpen(true)
      }
      notify(`已切换到 ${id}；记忆跨任务共享，对话历史各自独立。`, 'ok')
      void refreshSessions()
    },
    [notify, refreshSessions, resetConversationView, sessionId, sessions],
  )

  const createSession = useCallback(async () => {
    try {
      const { session_id } = await api.createSession()
      setSessionId(session_id)
      resetConversationView()
      notify(`新任务 ${session_id} 已就绪，说一句话开始。`, 'ok')
      void refreshSessions()
    } catch (error) {
      notify(describeError(error), 'bad')
    }
  }, [notify, refreshSessions, resetConversationView])

  const headerStatus = busy ? 'running' : (run?.status ?? (pending ? 'needs_input' : null))
  const canCancel = live && !busy && !gate
  const startedAt = consoleView?.started_at ?? 0
  // 终态 run 的 T+ 冻结在它的真实时长上；只有运行中才跟着墙上时钟走。
  const elapsedNow = live ? now : startedAt + (consoleView?.loop.duration_s ?? 0)

  const openDrawer = (key: DrawerKey) => {
    if (key === 'verify' && !runId) {
      notify('还没有可对账的任务：先跑一次。', 'warn')
      return
    }
    setDrawer((current) => (current === key ? null : key))
  }

  const page = (() => {
    if (nav === 'conclusion') {
      return <ConclusionPanel runId={runId} live={live} onRerun={(text) => void send(text)} />
    }
    if (nav === 'standards') return <StandardsLibrary runId={runId} sceneHint={consoleView?.goal ?? ''} />
    if (nav === 'environments') return <EnvironmentManager onChanged={() => void refreshEnvironments()} />
    if (nav === 'knowledge') return <KnowledgeMap />
    return null
  })()

  const sessionTitle = sessions.find((session) => session.session_id === sessionId)?.title || sessionId

  return (
    <div className="relative flex h-full flex-col bg-night-900">
      <a
        href="#main"
        className="sr-only focus:not-sr-only focus:absolute focus:left-4 focus:top-4 focus:z-50 focus:bg-night-700 focus:px-3 focus:py-2 focus:text-sm"
      >
        跳到主内容
      </a>

      <TopBar
        online={online}
        status={headerStatus}
        runId={runId}
        nav={nav}
        onNav={setNav}
        envName={activeEnvName}
        sessions={sessions}
        sessionId={sessionId}
        onSelectSession={(id) => void selectSession(id)}
        onCreateSession={() => void createSession()}
        startedAt={startedAt}
        now={elapsedNow}
        drawer={drawer}
        onDrawer={openDrawer}
        consoleOpen={consoleOpen}
        onConsole={() => setConsoleOpen((open) => !open)}
        waiting={Boolean(pending || gate)}
      />

      <main id="main" className="flex min-h-0 flex-1 flex-col">
        {nav === 'conversation' ? (
          <div className="flex min-h-0 flex-1">
            <RunLoopRail view={consoleView} topology={topology} />
            <ConversationScreen
              messages={messages}
              pending={pending}
              busy={busy}
              onChoice={choose}
              sessionTitle={sessionTitle}
              runId={runId}
              runStatus={run?.status ?? null}
              live={live}
              onCancel={canCancel ? () => void cancelRun() : undefined}
            />
            <RunTopologyRail view={consoleView} topology={topology} />
          </div>
        ) : (
          <div className="min-h-0 flex-1 overflow-y-auto scroll-thin">
            <div className="mx-auto w-full max-w-[1400px] px-6 py-6">
              {page}
              {nav === 'conclusion' && !runId ? (
                <p className="mt-4 text-sm text-text-tertiary">
                  还没有任务结论：在对话里说一句话，任务结束后这里会有一页结论。
                </p>
              ) : null}
            </div>
          </div>
        )}
      </main>

      {consoleOpen ? (
        <ConsoleDrawer runId={runId} status={run?.status ?? null} onClose={() => setConsoleOpen(false)}>
          <ConsoleMain
            view={consoleView}
            topology={topology}
            error={consoleError}
            loading={Boolean(runId) && !consoleView && !consoleError}
            onOpenConclusion={() => {
              setConsoleOpen(false)
              setNav('conclusion')
            }}
            onExport={() => runId && setExportRunId(runId)}
            onRerun={(text) => {
              setConsoleOpen(false)
              void send(text)
            }}
            onGoEnvironments={() => {
              setConsoleOpen(false)
              setNav('environments')
            }}
            canExport={Boolean(runId) && !live}
          />
        </ConsoleDrawer>
      ) : null}

      {gate ? (
        <ApprovalGate
          key={`${gate.step_id}:${gate.what}`}
          approval={gate}
          busy={busy}
          onDecide={(decision, comment) => void decide(decision, comment)}
        />
      ) : null}

      <CommandDeck
        onSubmit={(text) => void send(text)}
        busy={busy}
        blocked={Boolean(gate)}
        notice={busy && !notice ? '执行中：每一步都会落事件，运行台会实时更新。' : notice}
        noticeTone={noticeTone}
        chips={IDLE_CHIPS}
        choices={pending?.choices ?? []}
        onChoice={choose}
        onCancel={canCancel ? () => void cancelRun() : undefined}
        compact={nav === 'conversation'}
      />

      {drawer === 'logs' ? (
        <Drawer title="日志" subtitle="SSE · 业务链路" onClose={() => setDrawer(null)} wide>
          <LogsPanel sessionId={sessionId} runId={runId} />
        </Drawer>
      ) : null}

      {drawer === 'verify' && runId ? <VerifyDrawer runId={runId} onClose={() => setDrawer(null)} /> : null}

      {exportRunId ? <ExportModal runId={exportRunId} onClose={() => setExportRunId(null)} /> : null}

      {wizardOpen ? (
        <Wizard
          onGoEnvironments={() => setNav('environments')}
          onGoWorkbench={() => setNav('conversation')}
          onClose={() => setWizardOpen(false)}
        />
      ) : null}
    </div>
  )
}
