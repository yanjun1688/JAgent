import { useState } from 'react'
import { Bug, Check, ChevronDown, ChevronRight, Copy } from 'lucide-react'
import { toast } from 'sonner'
import { useDeveloperMode } from '@/context/developer-mode-provider'
import { Button } from '@/components/ui/button'

export interface DebugInfoItem {
  label: string
  value?: string | null
}

export function DebugInfoBox({ items }: { items: DebugInfoItem[] }) {
  const { devMode } = useDeveloperMode()
  const [manualOpen, setManualOpen] = useState(false)
  const [copied, setCopied] = useState(false)

  const valid = items.filter((item) => Boolean(item.value))
  if (valid.length === 0) return null

  const open = devMode || manualOpen
  const textToCopy = valid.map((i) => `${i.label}: ${i.value}`).join('\n')

  const copyAll = () => {
    void navigator.clipboard.writeText(textToCopy)
    setCopied(true)
    toast.success('已复制调试追踪信息')
    setTimeout(() => setCopied(false), 1500)
  }

  return (
    <div className='rounded-md border border-dashed bg-muted/20 px-3 py-2 text-[11px] text-muted-foreground'>
      <div className='flex items-center justify-between gap-2'>
        <button
          type='button'
          className='flex items-center gap-1.5 hover:text-foreground'
          onClick={() => setManualOpen((v) => !v)}
        >
          {open ? (
            <ChevronDown className='size-3.5' />
          ) : (
            <ChevronRight className='size-3.5' />
          )}
          <Bug className='size-3' />
          <span>技术调试信息</span>
        </button>
        <Button
          type='button'
          variant='ghost'
          size='sm'
          className='h-6 gap-1 px-2 text-[11px]'
          onClick={copyAll}
        >
          {copied ? (
            <Check className='size-3 text-emerald-600' />
          ) : (
            <Copy className='size-3' />
          )}
          复制 ID
        </Button>
      </div>
      {open && (
        <div className='mt-2 space-y-1 border-t pt-2 font-mono text-[11px]'>
          {valid.map((item) => (
            <div key={item.label} className='flex items-center justify-between gap-2'>
              <span className='text-muted-foreground'>{item.label}</span>
              <span className='truncate text-foreground'>{item.value}</span>
            </div>
          ))}
        </div>
      )}
    </div>
  )
}
