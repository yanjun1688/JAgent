import { Badge } from '@/components/ui/badge'
import { cn } from '@/lib/utils'
import { statusLabel } from '@/lib/format'

type StatusBadgeProps = {
  status?: string | null
  className?: string
}

/** One status vocabulary for runs/environments/standards. */
export function StatusBadge({ status, className }: StatusBadgeProps) {
  const value = status ?? ''
  const tone =
    value === 'completed' || value === 'active' || value === 'ok'
      ? 'border-emerald-200 bg-emerald-50 text-emerald-700 dark:border-emerald-900 dark:bg-emerald-950 dark:text-emerald-300'
      : value === 'failed' || value === 'invalid'
        ? 'border-red-200 bg-red-50 text-red-700 dark:border-red-900 dark:bg-red-950 dark:text-red-300'
        : value === 'waiting_human' || value === 'running' || value === 'queued'
          ? 'border-amber-200 bg-amber-50 text-amber-700 dark:border-amber-900 dark:bg-amber-950 dark:text-amber-300'
          : 'border-border bg-muted text-muted-foreground'

  return (
    <Badge variant='outline' className={cn('font-normal', tone, className)}>
      {statusLabel(value)}
    </Badge>
  )
}
