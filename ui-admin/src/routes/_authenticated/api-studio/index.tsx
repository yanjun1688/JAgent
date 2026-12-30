import { createFileRoute } from '@tanstack/react-router'
import { ApiStudioPage } from '@/features/api-studio'

export const Route = createFileRoute('/_authenticated/api-studio/')({
  component: ApiStudioPage,
})
