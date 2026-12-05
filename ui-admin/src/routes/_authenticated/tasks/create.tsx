import { createFileRoute } from '@tanstack/react-router'
import { NewTask } from '@/features/tasks/new-task'

export const Route = createFileRoute('/_authenticated/tasks/create')({
  component: NewTask,
})
