import { AlertTriangle, RotateCcw } from 'lucide-react'
import { Button } from '@/components/ui/button'

type ErrorStateProps = {
  title?: string
  message?: string
  onRetry?: () => void
}

export function ErrorState({ title = '读取失败', message, onRetry }: ErrorStateProps) {
  return (
    <div className='flex flex-col items-center justify-center gap-3 rounded-xl border border-dashed border-destructive/40 bg-destructive/5 px-6 py-12 text-center'>
      <div className='flex size-10 items-center justify-center rounded-full bg-destructive/10'>
        <AlertTriangle className='size-5 text-destructive' />
      </div>
      <div className='space-y-1'>
        <p className='text-sm font-medium'>{title}</p>
        {message ? <p className='max-w-lg text-sm text-muted-foreground'>{message}</p> : null}
      </div>
      {onRetry ? (
        <Button variant='outline' size='sm' onClick={onRetry}>
          <RotateCcw className='size-4' />
          重试
        </Button>
      ) : null}
    </div>
  )
}
