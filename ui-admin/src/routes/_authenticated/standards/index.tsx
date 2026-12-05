import { createFileRoute } from '@tanstack/react-router'
import { Standards } from '@/features/standards'

export const Route = createFileRoute('/_authenticated/standards/')({
  component: Standards,
})
