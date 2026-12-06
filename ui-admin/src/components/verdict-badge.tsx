import { Badge } from '@/components/ui/badge'
import { cn } from '@/lib/utils'
import { outcomeLabel, outcomeTone } from '@/lib/verdicts'

/**
 * 结论徽章：只显示三个词（过 / 不过 / 判不了）。
 *
 * 与 StatusBadge 分开是刻意的：StatusBadge 说的是执行生命周期
 * （completed / failed / running），VerdictBadge 说的是"这次到底过没过"。
 * 两者混用正是"执行完成被当成通过"的来源。
 */
export function VerdictBadge({ outcome, className }: { outcome?: string | null; className?: string }) {
  return (
    <Badge variant='outline' className={cn('font-normal', outcomeTone(outcome), className)}>
      {outcomeLabel(outcome)}
    </Badge>
  )
}
