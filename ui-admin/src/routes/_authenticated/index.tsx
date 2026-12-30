import { createFileRoute } from '@tanstack/react-router'
import { CommandOverview } from '@/features/overview'

export const Route = createFileRoute('/_authenticated/')({
  component: CommandOverview,
})
