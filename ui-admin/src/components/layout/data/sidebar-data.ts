import {
  BookOpen,
  FileJson,
  FileText,
  MessageSquare,
  Puzzle,
  ScrollText,
  Server,
  Settings,
  SquareTerminal,
} from 'lucide-react'
import { type NavGroup, type SidebarData } from '../types'

/**
 * 界面只保留一条主链路需要的入口。
 *
 * 一句话 → 工具执行 → 有标准文档就判定、没有就明说判不了。
 * 测试只是工具的一种，所以"检查项 / 验收 / 运行"这些测试专用页面不再出现在导航里。
 *
 *   对话（首页） → 资产（接口文档 / 判定标准 / 知识档案） → 系统（环境与设置）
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
    title: '资产',
    items: [
      { title: '接口文档', url: '/specs', icon: FileJson },
      { title: '判定标准', url: '/standards', icon: FileText },
      { title: '知识档案', url: '/knowledge', icon: BookOpen },
    ],
  },
  {
    title: '系统',
    items: [
      { title: '被测系统', url: '/environments', icon: Server },
      { title: '技能', url: '/skills', icon: Puzzle },
      { title: '日志', url: '/logs', icon: ScrollText },
      { title: '设置', url: '/settings', icon: Settings },
    ],
  },
]

export const sidebarData: SidebarData = {
  user: { name: '本地工作区', email: '', avatar: '' },
  teams: [{ name: 'JAgent', logo: SquareTerminal, plan: 'AI 验收工作台' }],
  navGroups,
}
