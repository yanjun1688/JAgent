import { useEffect, useRef, useState } from 'react'
import { ChatCircleDots, TerminalWindow, MonitorPlay, Moon, Plus, Sun } from '@phosphor-icons/react'
import { Led } from './Led'
import { runStatusLabel, runStatusTone } from '../lib/kernel'
import type { SessionSummary } from '../lib/api'
import { saveTheme, type Theme } from '../lib/theme'
import { cx } from '../lib/cx'

export type AppView = 'workspace' | 'console'

interface HeaderProps {
  status: string | null
  /** null until the health probe answers. */
  online: boolean | null
  sessions: SessionSummary[]
  sessionId: string
  onSelectSession: (id: string) => void
  onCreateSession: () => void
  /** 双视图（M8）：workspace=产品前台，console=排障后台。 */
  view: AppView
  onViewChange: (view: AppView) => void
  /** 顶栏常显"当前被测环境"（PRD 铁律 6：测错对象是最贵的事故）。 */
  activeEnvName: string | null
}

function sessionTitle(session: SessionSummary | undefined): string {
  if (!session) return ''
  return session.title || `对话 ${session.session_id}`
}

/**
 * City Pop wordmark + global switches. The health lamp is a fact (G4), the
 * session picker is D-034, the metric strip is D-031 S2 — none of it invents
 * state the runtime does not report.
 */
export function Header({
  status,
  online,
  sessions,
  sessionId,
  onSelectSession,
  onCreateSession,
  view,
  onViewChange,
  activeEnvName,
}: HeaderProps) {
  const tone = runStatusTone(status)
  const [open, setOpen] = useState(false)
  // main.tsx 已在挂载前 applyInitialTheme()——这里从 dataset 取当前值，两边不会不一致。
  const [theme, setTheme] = useState<Theme>(() =>
    document.documentElement.dataset.theme === 'light' ? 'light' : 'dark',
  )
  const toggleTheme = () => {
    const next: Theme = theme === 'dark' ? 'light' : 'dark'
    setTheme(next)
    saveTheme(next)
  }
  const menuRef = useRef<HTMLDivElement>(null)
  const current = sessions.find((session) => session.session_id === sessionId)

  useEffect(() => {
    if (!open) return
    const close = (event: MouseEvent) => {
      if (menuRef.current && !menuRef.current.contains(event.target as Node)) setOpen(false)
    }
    document.addEventListener('mousedown', close)
    return () => document.removeEventListener('mousedown', close)
  }, [open])

  return (
    <header className="panel-edge relative z-40 shrink-0 border-b border-night-500 bg-night-800/90">
      <div className="relative z-10 mx-auto flex w-full max-w-[1800px] items-center gap-4 px-4 py-2.5 sm:px-6">
        <div className="flex shrink-0 items-center gap-2.5">
          <Led tone="live" size="md" breathe={online !== false} />
          <span className="chrome animate-chrome-shine font-display text-lg font-bold tracking-[0.22em]">
            JAGENT
          </span>
          <span className="hidden font-mono text-[10px] uppercase tracking-[0.18em] text-neon-magenta neon-magenta-glow sm:inline">
            {theme === 'dark' ? 'v8 // NIGHT DRIVE' : 'v8 // DAY DRIVE'}
          </span>
        </div>

        <div className="hidden h-6 w-px bg-night-500 sm:block" />

        <div className="flex min-w-0 items-center gap-3">
          <div className="flex shrink-0 border border-night-500">
            {(
              [
                ['workspace', '工作台', <MonitorPlay key="w" size={12} aria-hidden />],
                ['console', '后台', <TerminalWindow key="c" size={12} aria-hidden />],
              ] as const
            ).map(([key, label, icon]) => (
              <button
                key={key}
                type="button"
                onClick={() => onViewChange(key)}
                title={key === 'workspace' ? '产品视角前台（工作台/被测环境）' : '排障视角后台（星图/日志/事件链）'}
                className={cx(
                  'flex items-center gap-1.5 px-2 py-1 text-xs transition-colors duration-300 ease-base',
                  view === key
                    ? 'bg-night-600 text-text-primary'
                    : 'text-text-secondary hover:text-text-primary',
                )}
              >
                {icon}
                {label}
              </button>
            ))}
          </div>
          <span className="flex shrink-0 items-center gap-2 border border-night-500 bg-night-700 px-2 py-1">
            <Led
              tone={tone}
              size="xs"
              breathe={status === 'running' || status === 'waiting_human' || status === 'planning'}
            />
            <span className="text-xs text-text-secondary">[{runStatusLabel(status)}]</span>
          </span>
          <span
            className="hidden shrink-0 items-center gap-1.5 border border-night-500 bg-night-700 px-2 py-1 sm:inline-flex"
            title={activeEnvName ? '当前被测目标（切换去「被测环境」页）' : '尚未绑定被测环境'}
          >
            <span className="font-mono text-[10px] uppercase tracking-[0.14em] text-text-tertiary">
              当前被测
            </span>
            <span className={cx('text-xs', activeEnvName ? 'text-neon-cyan' : 'text-text-tertiary')}>
              {activeEnvName ?? '未绑定'}
            </span>
          </span>
          <span className="hidden truncate text-xs text-text-tertiary lg:inline">
            不可逆的操作会先停下来，等你确认
          </span>
        </div>

        <div className="ml-auto flex shrink-0 items-center gap-2 sm:gap-3">
          <span
            className={cx(
              'hidden border px-2 py-1 font-mono text-xs sm:inline',
              online === true && 'border-led-ok/40 text-led-ok',
              online === false && 'border-led-bad/50 text-led-bad',
              online === null && 'border-night-500 text-text-tertiary',
            )}
            title={
              online === true
                ? '已连上本地服务'
                : online === false
                  ? '连不上本地服务：先启动 python -m jagent.api'
                  : '正在探测服务'
            }
          >
            {online === true ? 'LIVE' : online === false ? 'OFFLINE' : '…'}
          </span>

          <button
            type="button"
            onClick={toggleTheme}
            aria-label={theme === 'dark' ? '切换到白天主题' : '切换到夜晚主题'}
            title={theme === 'dark' ? '切换到白天主题' : '切换到夜晚主题'}
            className="flex items-center border border-night-500 px-2 py-1 text-xs text-text-secondary transition-colors duration-300 ease-base hover:border-neon-cyan/60 hover:text-text-primary"
          >
            {theme === 'dark' ? <Sun size={13} aria-hidden /> : <Moon size={13} aria-hidden />}
          </button>


          <div ref={menuRef} className="relative">
            <button
              type="button"
              onClick={() => setOpen((value) => !value)}
              aria-expanded={open}
              title="切换 / 新建对话（D-034 多对话）"
              className={cx(
                'flex max-w-[220px] items-center gap-1.5 border px-2 py-1 text-xs',
                'transition-colors duration-300 ease-base',
                open
                  ? 'border-neon-cyan/70 text-text-primary'
                  : 'border-night-500 text-text-secondary hover:border-neon-cyan/60 hover:text-text-primary',
              )}
            >
              <ChatCircleDots size={13} aria-hidden />
              <span className="truncate">{sessionTitle(current) || sessionId}</span>
            </button>

            {open ? (
              <div className="animate-neon-in absolute right-0 top-full z-50 mt-1 w-[280px] border border-night-500 bg-night-800 shadow-2xl">
                <div className="max-h-[280px] overflow-y-auto scroll-thin">
                  {sessions.length === 0 ? (
                    <p className="px-3 py-4 text-center text-xs text-text-tertiary">
                      还没有对话记录；发一条消息后这里会出现当前对话。
                    </p>
                  ) : (
                    <ul>
                      {sessions.map((session) => (
                        <li key={session.session_id} className="border-b border-night-600 last:border-0">
                          <button
                            type="button"
                            onClick={() => {
                              setOpen(false)
                              onSelectSession(session.session_id)
                            }}
                            className={cx(
                              'flex w-full flex-col gap-0.5 px-3 py-2 text-left transition-colors duration-300 ease-base',
                              session.session_id === sessionId ? 'bg-night-600' : 'hover:bg-night-600/60',
                            )}
                          >
                            <span className="flex items-center gap-2">
                              <Led
                                tone={session.session_id === sessionId ? 'flow' : 'off'}
                                size="xs"
                              />
                              <span className="min-w-0 flex-1 truncate text-xs text-text-primary">
                                {sessionTitle(session)}
                              </span>
                              <span className="shrink-0 font-mono text-[10px] tabular-nums text-text-tertiary">
                                {session.turns}轮/{session.runs}run
                              </span>
                            </span>
                            <span className="pl-4 font-mono text-[10px] text-text-tertiary">
                              {session.session_id}
                            </span>
                          </button>
                        </li>
                      ))}
                    </ul>
                  )}
                </div>
                <button
                  type="button"
                  onClick={() => {
                    setOpen(false)
                    onCreateSession()
                  }}
                  className="flex w-full items-center gap-2 border-t border-night-500 px-3 py-2 text-xs text-neon-cyan transition-colors duration-300 ease-base hover:bg-neon-cyan/10"
                >
                  <Plus size={13} aria-hidden />
                  新建对话
                </button>
              </div>
            ) : null}
          </div>
        </div>
      </div>
    </header>
  )
}
