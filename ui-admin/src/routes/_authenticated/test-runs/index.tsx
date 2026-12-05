import { createFileRoute } from '@tanstack/react-router'
import { TestRuns } from '@/features/test-runs'

export const Route = createFileRoute('/_authenticated/test-runs/')({
  component: TestRuns,
})
