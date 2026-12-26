import {
  Activity,
  BarChart3,
  Brain,
  MessageSquare,
  Puzzle,
  ScrollText,
  Server,
  Settings,
  SquareTerminal,
} from 'lucide-react'
import { type NavGroup, type SidebarData } from '../types'

/**
 * 导航收敛为核心能力区与系统区：工作台 / 技能 / 长期记忆 / 执行记录 / 观测与评测 / 工具与 MCP。
 */
export const navGroups: NavGroup[] = [
  {
    title: '核心',
    items: [
      { title: '工作台', url: '/', icon: MessageSquare },
      { title: '技能', url: '/skills', icon: Puzzle },
      { title: '长期记忆', url: '/memory', icon: Brain },
      { title: '执行记录', url: '/runs', icon: Activity },
      { title: '观测与评测', url: '/analytics', icon: BarChart3 },
      { title: '工具与 MCP', url: '/environments', icon: Server },
    ],
  },
  {
    title: '系统',
    items: [
      { title: '运行日志', url: '/logs', icon: ScrollText },
      { title: '设置', url: '/settings', icon: Settings },
    ],
  },
]

export const sidebarData: SidebarData = {
  user: { name: '本地工作区', email: '', avatar: '' },
  teams: [{ name: 'JAgent', logo: SquareTerminal, plan: '智能体工作台' }],
  navGroups,
}
