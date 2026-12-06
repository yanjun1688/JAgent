import { createFileRoute } from '@tanstack/react-router'
import { Verdicts } from '@/features/verdicts'

export const Route = createFileRoute('/_authenticated/verdicts/')({
  component: Verdicts,
})
