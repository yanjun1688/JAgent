import { createFileRoute } from '@tanstack/react-router'
import { ChatHome } from '@/features/chat'

/** 首页 = 对话框（唯一入口）。 */
export const Route = createFileRoute('/_authenticated/')({
  component: ChatHome,
})
