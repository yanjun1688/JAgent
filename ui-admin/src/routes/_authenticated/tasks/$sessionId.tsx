/* eslint-disable react-refresh/only-export-components */
import { createFileRoute } from '@tanstack/react-router'
import { TaskDetail } from '@/features/tasks/task-detail'

function TaskDetailRoute() {
  const { sessionId } = Route.useParams()
  return <TaskDetail key={sessionId} sessionId={sessionId} />
}

export const Route = createFileRoute('/_authenticated/tasks/$sessionId')({
  component: TaskDetailRoute,
})
