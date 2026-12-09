import {
  Activity,
  BookOpen,
  MessageSquare,
  Puzzle,
  ScrollText,
  Server,
  Settings,
  SquareTerminal,
} from 'lucide-react'
import { type NavGroup, type SidebarData } from '../types'

/**
 * 界面只保留 Agent 工作台需要的入口。
 *
 * 一句话 → 工具执行 → 观察运行（过程 / 证据 / 导出）。
 * 测试不是产品面，而是 agent 可用的一种工具。
 */
export const navGroups: NavGroup[] = [
  {
    title: '对话',
    items: [
      { title: '对话', url: '/', icon: MessageSquare },
      { title: '历史', url: '/tasks', icon: ScrollText },
    ],
  },
  {
    title: '运行',
    items: [{ title: '运行', url: '/runs', icon: Activity }],
  },
  {
    title: '资产',
    items: [
      { title: 'MCP 服务', url: '/environments', icon: Server },
      { title: '能力清单', url: '/knowledge', icon: BookOpen },
    ],
  },
  {
    title: '系统',
    items: [
      { title: '技能（规划中）', url: '/skills', icon: Puzzle },
      { title: '日志', url: '/logs', icon: ScrollText },
      { title: '设置', url: '/settings', icon: Settings },
    ],
  },
]

export const sidebarData: SidebarData = {
  user: { name: '本地工作区', email: '', avatar: '' },
  teams: [{ name: 'JAgent', logo: SquareTerminal, plan: '本地 Agent 工作台' }],
  navGroups,
}
