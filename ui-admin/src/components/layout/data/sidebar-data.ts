import {
  Activity,
  BookOpen,
  CheckCircle2,
  Compass,
  FileJson,
  FlaskConical,
  MessageSquare,
  PlayCircle,
  Puzzle,
  ScrollText,
  Server,
  Settings,
  SquareTerminal,
  Target,
} from 'lucide-react'
import { type NavGroup, type SidebarData } from '../types'

/**
 * 导航回答"我要干什么"，不是"系统里有什么"。
 *
 * 真实反馈：8 个平级入口里同时出现「结论 / 运行 / 测试结果 / 探索 / 任务」，
 * 用户不知道从哪开始。现在收敛为一条主路径：
 *
 *   结论（看结果）→ 执行（看跑过什么）→ 测试资产（准备输入）→ 助手 / 系统
 *
 * 「运行」和「测试结果」不再平级：它们是"执行"下的两种记录
 * （对话执行 / 测试执行），因为两者判定语义不同，不能合成一个状态。
 */
export const navGroups: NavGroup[] = [
  {
    title: '验收',
    items: [
      { title: '结论', url: '/verdicts', icon: CheckCircle2 },
      {
        title: '执行',
        icon: PlayCircle,
        items: [
          { title: '对话执行', url: '/runs', icon: MessageSquare },
          { title: '测试执行', url: '/test-runs', icon: Activity },
        ],
      },
    ],
  },
  {
    title: '测试资产',
    items: [
      { title: 'API 文档', url: '/specs', icon: FileJson },
      { title: '测试计划', url: '/plans', icon: FlaskConical },
      { title: '标准库', url: '/standards', icon: Target },
      { title: 'AI 找场景', url: '/explore', icon: Compass },
    ],
  },
  {
    title: '助手',
    items: [{ title: '任务', url: '/tasks', icon: MessageSquare }],
  },
  {
    title: '系统',
    items: [
      { title: '被测环境', url: '/environments', icon: Server },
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
