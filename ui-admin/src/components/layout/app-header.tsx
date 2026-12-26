import { Link } from '@tanstack/react-router'
import { Code2, Plus } from 'lucide-react'
import { toast } from 'sonner'
import { useDeveloperMode } from '@/context/developer-mode-provider'
import { Header } from '@/components/layout/header'
import { Search } from '@/components/search'
import { ThemeSwitch } from '@/components/theme-switch'
import { ConfigDrawer } from '@/components/config-drawer'
import { Button } from '@/components/ui/button'

export function AppHeader() {
  const { devMode, toggleDevMode } = useDeveloperMode()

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
      <Button
        type='button'
        size='sm'
        variant={devMode ? 'secondary' : 'ghost'}
        className='h-8 gap-1 px-2 text-xs'
        title='开启后显示内部追踪 ID 与工作区路径，便于排障'
        onClick={() => {
          const next = !devMode
          toggleDevMode()
          toast.success(
            next
              ? '已开启开发者模式（显示内部追踪 ID）'
              : '已关闭开发者模式（隐藏内部 ID）'
          )
        }}
      >
        <Code2 className='size-3.5' />
        <span className='hidden md:inline'>
          {devMode ? '开发者模式: 开' : '开发者模式'}
        </span>
      </Button>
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
