import {
  BookOpen,
  CheckCircle2,
  FileJson,
  FlaskConical,
  MessageSquare,
  Puzzle,
  ScrollText,
  Server,
  Settings,
  SquareTerminal,
  Target,
} from 'lucide-react'
import { type NavGroup, type SidebarData } from '../types'

/**
 * 导航 = 用户的活，不是系统里的对象。
 *
 * 一条直线：接口文档 → 检查项 → 跑 → 验收结论。
 * 「验收」是一个入口（结论 / 记录两个 tab），不再并列"运行"和"测试结果"。
 * 「对话」是助手，不是第二条产品线。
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
    title: '验收',
    items: [{ title: '验收', url: '/verdicts', icon: CheckCircle2 }],
  },
  {
    title: '准备',
    items: [
      { title: '接口文档', url: '/specs', icon: FileJson },
      { title: '检查项', url: '/plans', icon: FlaskConical },
    ],
  },
  {
    title: '系统',
    items: [
      { title: '被测系统', url: '/environments', icon: Server },
      { title: '判定标准', url: '/standards', icon: Target },
      { title: '知识档案', url: '/knowledge', icon: BookOpen },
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
