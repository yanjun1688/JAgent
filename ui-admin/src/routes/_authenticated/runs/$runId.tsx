/* eslint-disable react-refresh/only-export-components */
import { createFileRoute } from '@tanstack/react-router'
import { RunDetail } from '@/features/runs/run-detail'

function RunDetailRoute() {
  const { runId } = Route.useParams()
  return <RunDetail runId={runId} />
}

export const Route = createFileRoute('/_authenticated/runs/$runId')({
  component: RunDetailRoute,
})
