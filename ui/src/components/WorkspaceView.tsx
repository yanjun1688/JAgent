import { useState } from 'react'
import { CheckCircle, Plus } from '@phosphor-icons/react'
import { ConclusionPanel } from './ConclusionPanel'
import { EnvironmentManager } from './EnvironmentManager'
import { KnowledgeMap } from './KnowledgeMap'
import { StandardsLibrary } from './StandardsLibrary'
import { Wizard, wizardDone } from './Wizard'
import { Led } from './Led'
import type { SessionSummary } from '../lib/api'
import { cx } from '../lib/cx'

type WorkspaceTab = 'workbench' | 'environments' | 'standards' | 'knowledge' | 'conclusion'

interface WorkspaceViewProps {
  /** 对话区（工作台中栏）：App 持有全部对话状态，这里只负责摆位。 */
  children: React.ReactNode
  sessions: SessionSummary[]
  sessionId: string
  onSelectSession: (id: string) => void
  onCreateSession: () => void
  /** 顶栏常显"当前被测环境"的数据源变化时通知 App 重新拉取。 */
  onEnvironmentsChanged: () => void
  /** 结论页（PRD S5）：判定与签发都从事件/账本现取，App 不缓存第二套状态。 */
  runId: string | null
  live: boolean
  onRerun: (text: string) => void
}

function sessionTitle(session: SessionSummary | undefined): string {
  if (!session) return ''
  return session.title || `对话 ${session.session_id}`
}

/**
 * 前台（产品视角，PRD §5）：工作台 + 被测环境管理 + 首次向导 + 任务列表。
 *
 * 与后台（console 视图）共用同一个 SPA 状态与 API——零路由依赖（模块规格 M8），
 * 切换入口在 Header。"任务" = session（D-086 对账缺口⑨）：左栏是任务列表，
 * 徽标来自会话指标，新建任务 = 新建对话。
 */
export function WorkspaceView({
  children,
  sessions,
  sessionId,
  onSelectSession,
  onCreateSession,
  onEnvironmentsChanged,
  runId,
  live,
  onRerun,
}: WorkspaceViewProps) {
  const [tab, setTab] = useState<WorkspaceTab>('workbench')
  const [wizardOpen, setWizardOpen] = useState(() => !wizardDone())

  return (
    <div className="relative flex min-h-0 flex-1 flex-col">
      {wizardOpen ? (
        <Wizard
          onGoEnvironments={() => setTab('environments')}
          onGoWorkbench={() => setTab('workbench')}
          onClose={() => setWizardOpen(false)}
        />
      ) : null}

      <nav className="flex shrink-0 items-center gap-2 border-b border-night-600 bg-night-800/50 px-4 py-1.5 sm:px-6">
        {(
          [
            ['workbench', '工作台'],
            ['environments', '被测环境'],
            ['standards', '标准库'],
            ['knowledge', '资产地图'],
            ['conclusion', '结论页'],
          ] as const
        ).map(([key, label]) => (
          <button
            key={key}
            type="button"
            onClick={() => setTab(key)}
            className={cx(
              'border px-3 py-1 font-mono text-[11px] uppercase tracking-[0.14em] transition-colors duration-300 ease-base',
              tab === key
                ? 'border-neon-cyan/70 text-text-primary'
                : 'border-night-500 text-text-secondary hover:border-neon-cyan/60 hover:text-text-primary',
            )}
          >
            {label}
          </button>
        ))}
      </nav>

      {tab === 'conclusion' ? (
        <ConclusionPanel runId={runId} live={live} onRerun={onRerun} />
      ) : tab === 'standards' ? (
        <div className="min-h-0 flex-1 overflow-y-auto scroll-thin">
          <StandardsLibrary />
        </div>
      ) : tab === 'knowledge' ? (
        <div className="min-h-0 flex-1 overflow-y-auto scroll-thin">
          <KnowledgeMap />
        </div>
      ) : tab === 'environments' ? (
        <div className="min-h-0 flex-1 overflow-y-auto scroll-thin">
          <EnvironmentManager onChanged={onEnvironmentsChanged} />
        </div>
      ) : (
        <div className="flex min-h-0 flex-1">
          <aside className="hidden w-[230px] shrink-0 flex-col border-r border-night-600 bg-night-800/40 md:flex">
            <div className="flex items-center justify-between border-b border-night-600 px-3 py-2">
              <span className="font-mono text-[11px] uppercase tracking-[0.14em] text-text-secondary">
                任务
              </span>
              <button
                type="button"
                onClick={onCreateSession}
                title="新建任务（= 新开一个对话）"
                className="flex items-center gap-1 border border-neon-cyan/50 px-2 py-0.5 text-[11px] text-neon-cyan hover:bg-neon-cyan/10"
              >
                <Plus size={12} aria-hidden />
                新建
              </button>
            </div>
            <ul className="min-h-0 flex-1 overflow-y-auto scroll-thin">
              {sessions.length === 0 ? (
                <li className="px-3 py-4 text-xs text-text-tertiary">
                  发一条消息后，当前任务会出现在这里。
                </li>
              ) : (
                sessions.map((session) => (
                  <li key={session.session_id}>
                    <button
                      type="button"
                      onClick={() => onSelectSession(session.session_id)}
                      className={cx(
                        'flex w-full items-center gap-2 px-3 py-2 text-left transition-colors duration-300 ease-base',
                        session.session_id === sessionId ? 'bg-night-600' : 'hover:bg-night-600/60',
                      )}
                    >
                      <Led tone={session.session_id === sessionId ? 'flow' : 'off'} size="xs" />
                      <span className="min-w-0 flex-1 truncate text-xs text-text-primary">
                        {sessionTitle(session) || '未命名任务'}
                      </span>
                      <span className="shrink-0 font-mono text-[10px] tabular-nums text-text-tertiary">
                        {session.turns}轮
                      </span>
                    </button>
                  </li>
                ))
              )}
            </ul>
            <div className="border-t border-night-600 px-3 py-2 text-[10px] leading-5 text-text-tertiary">
              <p className="flex items-center gap-1">
                <CheckCircle size={11} className="text-led-ok" aria-hidden />
                每条结论都标"怎么判出来的"
              </p>
              <p>AI 意见仅供参考，判定要么是机器核对，要么是你确认过的标准。</p>
            </div>
          </aside>
          <main className="flex min-h-0 min-w-0 flex-1 flex-col">{children}</main>
        </div>
      )}
    </div>
  )
}
