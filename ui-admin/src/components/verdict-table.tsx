import type { VerdictItem } from '@/lib/jagent'
import { VerdictBadge } from '@/components/verdict-badge'
import { basisLabel, expectationText, formatVerdictAt, subjectTitle } from '@/lib/verdicts'
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from '@/components/ui/table'

/**
 * 结论表：一行一条期望。
 *
 * `compact` 用于执行详情内嵌（去掉说明与时间两列）；
 * 结论页用完整列。两处共用同一个渲染，避免各自造一份。
 */
export function VerdictTable({ items, compact = false }: { items: VerdictItem[]; compact?: boolean }) {
  return (
    <div className='overflow-hidden rounded-xl border'>
      <Table>
        <TableHeader>
          <TableRow>
            <TableHead>对象</TableHead>
            <TableHead>期望</TableHead>
            <TableHead>结论</TableHead>
            <TableHead>谁判的</TableHead>
            {compact ? null : <TableHead>说明</TableHead>}
            {compact ? null : <TableHead className='text-right'>时间</TableHead>}
          </TableRow>
        </TableHeader>
        <TableBody>
          {items.map((item, index) => (
            <TableRow key={`${item.source.kind}-${item.source.id}-${item.subject.step_id}-${index}`}>
              <TableCell className='font-mono text-xs'>{subjectTitle(item.subject)}</TableCell>
              <TableCell className='text-xs'>{expectationText(item.expectation)}</TableCell>
              <TableCell>
                <VerdictBadge outcome={item.outcome} />
              </TableCell>
              <TableCell className='text-xs text-muted-foreground'>{basisLabel(item.basis)}</TableCell>
              {compact ? null : (
                <TableCell className='max-w-[320px] truncate text-xs text-muted-foreground'>
                  {item.detail || '—'}
                </TableCell>
              )}
              {compact ? null : (
                <TableCell className='text-right text-xs text-muted-foreground'>
                  {formatVerdictAt(item.at)}
                </TableCell>
              )}
            </TableRow>
          ))}
        </TableBody>
      </Table>
    </div>
  )
}
