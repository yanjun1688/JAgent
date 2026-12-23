import { createFileRoute } from '@tanstack/react-router'
import { JobsPanel } from '@/features/jobs'

export const Route = createFileRoute('/_authenticated/jobs/')({
  component: JobsPanel,
})
