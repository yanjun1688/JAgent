import {
  Activity,
  BarChart3,
  FlaskConical,
  LayoutGrid,
  MessageSquare,
  ScrollText,
  Server,
  Settings,
  ShieldAlert,
  SquareTerminal,
} from 'lucide-react'
import { type NavGroup, type SidebarData } from '../types'

/**
 * 导航收敛为 AI 对话入口、全业务工作台与 API 测试 / AIOps 运维双核平台。
 */
export const navGroups: NavGroup[] = [
  {
    title: '核心',
    items: [
      { title: 'AI 对话', url: '/', icon: MessageSquare },
      { title: '工作台', url: '/workbench', icon: LayoutGrid },
      { title: '运维中心', url: '/ops', icon: ShieldAlert },
      { title: 'API 验真', url: '/api-studio', icon: FlaskConical },
      { title: '执行记录', url: '/runs', icon: Activity },
      { title: '观测与上下文', url: '/analytics', icon: BarChart3 },
      { title: '工具与凭据', url: '/environments', icon: Server },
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
  teams: [{ name: 'JAgent', logo: SquareTerminal, plan: 'API 测试与 AIOps 运维平台' }],
  navGroups,
}
