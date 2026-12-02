import { useEffect, useRef, useState } from 'react'
import {
  ChatCircleDots,
  Plus,
  Pulse,
  ShieldCheck,
  TerminalWindow,
} from '@phosphor-icons/react'
import type { SessionSummary } from '../lib/api'
import { fmtElapsed } from '../lib/console'
import { runStatusLabel, runStatusTone } from '../lib/kernel'
import { cx } from '../lib/cx'
import { Led } from '../components/Led'

export type NavKey = 'conversation' | 'conclusion' | 'standards' | 'environments' | 'knowledge'
export type DrawerKey = 'logs' | 'verify'

export const NAV_ITEMS: { key: NavKey; label: string }[] = [
  { key: 'conversation', label: '对话' },
  { key: 'conclusion', label: '结论' },
  { key: 'standards', label: '标准库' },
  { key: 'environments', label: '被测环境' },
  { key: 'knowledge', label: '资产地图' },
]

interface TopBarProps {
  online: boolean | null
  status: string | null
  runId: string | null
  nav: NavKey
  onNav: (nav: NavKey) => void
  envName: string | null
  sessions: SessionSummary[]
  sessionId: string
  onSelectSession: (id: string) => void
  onCreateSession: () => void
  startedAt: number
  now: number
  drawer: DrawerKey | null
  onDrawer: (drawer: DrawerKey) => void
  /** 运行台抽屉状态与开关：环/步骤/事件流/拓扑在右上角抽屉里。 */
  consoleOpen: boolean
  onConsole: () => void
  /** 有待处理对话（追问/审批）时给"对话"一个标记。 */
  waiting: boolean
}

function sessionTitle(session: SessionSummary | undefined): string {
  if (!session) return ''
  return session.title || `对话 ${session.session_id}`
}

/**
 * 顶栏只放事实：服务灯、运行状态、run 身份、当前被测、用时、任务菜单。
 * 导航是条件渲染，不引入路由。
 */
export function TopBar({
  online,
  status,
  runId,
  nav,
  onNav,
  envName,
  sessions,
  sessionId,
  onSelectSession,
  onCreateSession,
  startedAt,
  now,
  drawer,
  onDrawer,
  consoleOpen,
  onConsole,
  waiting,
}: TopBarProps) {
  const [menu, setMenu] = useState(false)
  const menuRef = useRef<HTMLDivElement>(null)
  const current = sessions.find((session) => session.session_id === sessionId)
  const tone = runStatusTone(status)

  useEffect(() => {
    if (!menu) return
    const close = (event: MouseEvent) => {
      if (menuRef.current && !menuRef.current.contains(event.target as Node)) setMenu(false)
    }
    document.addEventListener('mousedown', close)
    return () => document.removeEventListener('mousedown', close)
  }, [menu])

  return (
    <header className="flex h-14 shrink-0 items-center gap-4 border-b border-night-500 bg-night-900 px-4">
      <div className="flex shrink-0 items-center gap-2">
        <Led tone={online === false ? 'bad' : 'ok'} size="sm" breathe={online !== false} />
        <span className="font-display text-base font-semibold tracking-[0.24em] text-text-primary">JAGENT</span>
        <span className="font-mono text-xs text-text-tertiary">// SYS.CONSOLE</span>
      </div>

      <span className="flex shrink-0 items-center gap-2 border border-night-500 px-2 py-1">
        <Led tone={tone} size="xs" breathe={status === 'running' || status === 'waiting_human'} />
        <span className={cx('text-xs', status ? 'text-text-secondary' : 'text-text-tertiary')}>
          [{runStatusLabel(status)}]
        </span>
      </span>

      <span className="hidden max-w-44 truncate font-mono text-xs text-text-tertiary md:inline">
        {runId ?? 'run —'}
      </span>

      <nav aria-label="主导航" className="flex shrink-0 items-stretch self-stretch">
        {NAV_ITEMS.map((item) => (
          <button
            key={item.key}
            type="button"
            aria-current={nav === item.key ? 'page' : undefined}
            onClick={() => onNav(item.key)}
            className={cx(
              'relative px-3 text-sm transition-colors duration-300 ease-base',
              nav === item.key ? 'text-text-primary' : 'text-text-secondary hover:text-text-primary',
            )}
          >
            {item.label}
            {item.key === 'conversation' && waiting ? (
              <span aria-hidden className="absolute right-1 top-2 h-1.5 w-1.5 rounded-full bg-led-warn" />
            ) : null}
            {nav === item.key ? (
              <span aria-hidden className="absolute inset-x-2 bottom-0 h-px bg-neon-cyan" />
            ) : null}
          </button>
        ))}
      </nav>

      <div className="ml-auto flex shrink-0 items-center gap-3">
        <span className="hidden items-center gap-2 2xl:flex" title="当前被测目标（切换去「被测环境」页）">
          <span className="rule-label">被测</span>
          <span className={cx('max-w-40 truncate text-xs', envName ? 'text-text-primary' : 'text-text-tertiary')}>
            {envName ?? '未绑定'}
          </span>
        </span>

        <span className="hidden font-mono text-xs tabular-nums text-text-tertiary sm:inline">
          {startedAt ? fmtElapsed(startedAt, now) : 'T+00:00'}
        </span>

        <div className="flex items-center gap-1.5">
          <button
            type="button"
            onClick={onConsole}
            aria-pressed={consoleOpen}
            title="打开过程详情（目标 / 步骤 / 事件流 / 结论）"
            className={cx(
              'flex h-9 items-center gap-1.5 border px-2 transition-colors duration-300 ease-base',
              consoleOpen
                ? 'border-neon-cyan bg-night-700 text-text-primary'
                : 'border-night-500 text-text-secondary hover:text-text-primary',
            )}
          >
            <Pulse size={15} aria-hidden />
            <span className="hidden text-xs xl:inline">过程详情</span>
          </button>

          {(
            [
              ['logs', '日志', TerminalWindow],
              ['verify', '验证', ShieldCheck],
            ] as const
          ).map(([key, label, Icon]) => (
            <button
              key={key}
              type="button"
              onClick={() => onDrawer(key)}
              title={`打开${label}抽屉`}
              aria-pressed={drawer === key}
              className={cx(
                'flex h-9 w-9 items-center justify-center border border-night-500 transition-colors duration-300 ease-base',
                drawer === key ? 'bg-night-700 text-text-primary' : 'text-text-secondary hover:text-text-primary',
              )}
            >
              <Icon size={15} aria-hidden />
            </button>
          ))}
        </div>

        <div ref={menuRef} className="relative">
          <button
            type="button"
            onClick={() => setMenu((value) => !value)}
            aria-expanded={menu}
            title="切换 / 新建任务（任务 = 对话）"
            className={cx(
              'flex h-9 max-w-44 items-center gap-1.5 border px-2 text-xs',
              'transition-colors duration-300 ease-base',
              menu ? 'border-neon-cyan text-text-primary' : 'border-night-500 text-text-secondary hover:text-text-primary',
            )}
          >
            <ChatCircleDots size={13} aria-hidden />
            <span className="truncate">{sessionTitle(current) || sessionId}</span>
          </button>

          {menu ? (
            <div className="animate-neon-in absolute right-0 top-full z-50 mt-1 w-72 border border-night-500 bg-night-800">
              <div className="max-h-72 overflow-y-auto scroll-thin">
                {sessions.length === 0 ? (
                  <p className="px-3 py-4 text-center text-xs text-text-tertiary">
                    还没有任务；发一条消息后这里会出现当前任务。
                  </p>
                ) : (
                  <ul>
                    {sessions.map((session) => (
                      <li key={session.session_id} className="border-b border-night-600 last:border-0">
                        <button
                          type="button"
                          onClick={() => {
                            setMenu(false)
                            onSelectSession(session.session_id)
                          }}
                          className={cx(
                            'flex w-full items-center gap-2 px-3 py-2 text-left transition-colors duration-300 ease-base',
                            session.session_id === sessionId ? 'bg-night-600' : 'hover:bg-night-600/60',
                          )}
                        >
                          <Led tone={session.session_id === sessionId ? 'flow' : 'off'} size="xs" />
                          <span className="min-w-0 flex-1 truncate text-xs text-text-primary">
                            {sessionTitle(session)}
                          </span>
                          <span className="shrink-0 font-mono text-xs tabular-nums text-text-tertiary">
                            {session.turns}轮/{session.runs}run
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
                  setMenu(false)
                  onCreateSession()
                }}
                className="flex w-full items-center gap-2 border-t border-night-500 px-3 py-2 text-xs text-text-secondary transition-colors duration-300 ease-base hover:bg-night-700 hover:text-text-primary"
              >
                <Plus size={13} aria-hidden />
                新建任务
              </button>
            </div>
          ) : null}
        </div>
      </div>
    </header>
  )
}
