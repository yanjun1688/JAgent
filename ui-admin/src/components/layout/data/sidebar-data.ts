import {
  Activity,
  BookOpen,
  CheckCircle2,
  Compass,
  FileJson,
  FlaskConical,
  LayoutDashboard,
  ListTodo,
  PlayCircle,
  Puzzle,
  ScrollText,
  Server,
  Settings,
  SquareTerminal,
  Target,
} from 'lucide-react'
import { type NavGroup, type SidebarData } from '../types'

export const navGroups: NavGroup[] = [
  {
    title: '测试',
    items: [
      { title: '总览', url: '/', icon: LayoutDashboard },
      { title: '结论', url: '/verdicts', icon: CheckCircle2 },
      { title: 'API 文档', url: '/specs', icon: FileJson },
      { title: '测试计划', url: '/plans', icon: FlaskConical },
      { title: '测试结果', url: '/test-runs', icon: Activity },
      { title: '探索', url: '/explore', icon: Compass },
      { title: '任务', url: '/tasks', icon: ListTodo },
      { title: '运行', url: '/runs', icon: PlayCircle },
    ],
  },
  {
    title: '资产',
    items: [
      { title: '标准库', url: '/standards', icon: Target },
      { title: '被测环境', url: '/environments', icon: Server },
      { title: '知识档案', url: '/knowledge', icon: BookOpen },
    ],
  },
  {
    title: '系统',
    items: [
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
