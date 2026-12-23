import {
  Activity,
  BarChart3,
  Layers,
  MessageSquare,
  ScrollText,
  Server,
  Settings,
  SquareTerminal,
} from 'lucide-react'
import { type NavGroup, type SidebarData } from '../types'

/**
 * 导航收敛为 4 个核心心智：工作台 / 执行记录 / 工具与 MCP / 系统。
 */
export const navGroups: NavGroup[] = [
  {
    title: '核心',
    items: [
      { title: '工作台', url: '/', icon: MessageSquare },
      { title: '多轮任务', url: '/jobs', icon: Layers },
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
