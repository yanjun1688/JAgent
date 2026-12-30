import { createFileRoute } from '@tanstack/react-router'
import { OpsCenter } from '@/features/ops'

export const Route = createFileRoute('/_authenticated/ops/')({
  component: OpsCenter,
})
