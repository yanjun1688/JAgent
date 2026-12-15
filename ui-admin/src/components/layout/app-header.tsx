import { Link } from '@tanstack/react-router'
import { Plus } from 'lucide-react'
import { Header } from '@/components/layout/header'
import { Search } from '@/components/search'
import { ThemeSwitch } from '@/components/theme-switch'
import { ConfigDrawer } from '@/components/config-drawer'
import { Button } from '@/components/ui/button'

export function AppHeader() {
  return (
    <Header fixed>
      <div className='me-auto flex min-w-0 items-center gap-2 text-sm'>
        <Link to='/' className='font-semibold whitespace-nowrap'>
          JAgent
        </Link>
        <span className='text-muted-foreground/40'>/</span>
        <span className='hidden truncate text-muted-foreground sm:inline'>
          智能体工作台
        </span>
      </div>

      <Search placeholder='搜索…' />
      <ThemeSwitch />
      <ConfigDrawer />

      <Button size='sm' asChild>
        <Link to='/'>
          <Plus className='size-4' />
          <span className='hidden sm:inline'>新对话</span>
        </Link>
      </Button>
    </Header>
  )
}
