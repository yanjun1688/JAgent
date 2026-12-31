import { useState } from 'react'
import { ChevronDown, ChevronRight, HelpCircle } from 'lucide-react'
import { Button } from '@/components/ui/button'

interface UsageGuideCardProps {
  title: string
  steps: string[]
  defaultOpen?: boolean
}

export function UsageGuideCard({
  title,
  steps,
  defaultOpen = true,
}: UsageGuideCardProps) {
  const [open, setOpen] = useState(defaultOpen)

  return (
    <div className='rounded-lg border bg-muted/30 px-4 py-3 text-xs'>
      <div className='flex items-center justify-between gap-2'>
        <div className='flex items-center gap-2 font-medium text-foreground'>
          <HelpCircle className='size-4 text-primary' />
          <span>{title}</span>
        </div>
        <Button
          type='button'
          size='sm'
          variant='ghost'
          className='h-6 px-2 text-[11px] text-muted-foreground'
          onClick={() => setOpen((v) => !v)}
        >
          {open ? (
            <>
              <ChevronDown className='size-3.5' />
              收起说明
            </>
          ) : (
            <>
              <ChevronRight className='size-3.5' />
              查看使用说明
            </>
          )}
        </Button>
      </div>
      {open ? (
        <ol className='mt-2 list-inside list-decimal space-y-1 text-muted-foreground'>
          {steps.map((step, idx) => (
            <li key={idx}>{step}</li>
          ))}
        </ol>
      ) : null}
    </div>
  )
}
