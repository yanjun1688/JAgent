import { createFileRoute } from '@tanstack/react-router'
import { Specs } from '@/features/specs'

export const Route = createFileRoute('/_authenticated/specs/')({
  component: Specs,
})
