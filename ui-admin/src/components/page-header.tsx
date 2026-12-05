import type { ReactNode } from 'react'

type PageHeaderProps = {
  title: string
  description?: string
  actions?: ReactNode
}

export function PageHeader({ title, description, actions }: PageHeaderProps) {
  return (
    <div className='flex flex-wrap items-end justify-between gap-3'>
      <div className='min-w-0 space-y-1'>
        <h1 className='truncate text-2xl font-bold tracking-tight' title={title}>
          {title}
        </h1>
        {description ? (
          <p className='max-w-2xl text-sm text-muted-foreground'>{description}</p>
        ) : null}
      </div>
      {actions ? <div className='flex items-center gap-2'>{actions}</div> : null}
    </div>
  )
}
