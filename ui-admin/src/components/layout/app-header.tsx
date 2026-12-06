import { Link } from '@tanstack/react-router'
import { useQuery } from '@tanstack/react-query'
import { Plus, Server } from 'lucide-react'
import { api } from '@/lib/jagent'
import { Header } from '@/components/layout/header'
import { Search } from '@/components/search'
import { ThemeSwitch } from '@/components/theme-switch'
import { ConfigDrawer } from '@/components/config-drawer'
import { Button } from '@/components/ui/button'

export function AppHeader() {
  const environments = useQuery({
    queryKey: ['environments'],
    queryFn: () => api.listEnvironments(),
    staleTime: 30_000,
  })
  const active = environments.data?.environments.find(
    (row) => row.env_id === environments.data?.active,
  )

  return (
    <Header fixed>
      <div className='me-auto flex min-w-0 items-center gap-2 text-sm'>
        <Link to='/' className='font-semibold whitespace-nowrap'>
          JAgent
        </Link>
        <span className='text-muted-foreground/40'>/</span>
        <span className='hidden truncate text-muted-foreground sm:inline'>
          AI 验收工作台
        </span>
      </div>

      <Button variant='outline' size='sm' asChild className='hidden sm:flex' title='切换被测系统'>
        <Link to='/environments'>
          <Server className='size-4' />
          <span className='max-w-36 truncate'>
            被测：{active ? active.name || active.env_id : '未绑定'}
          </span>
        </Link>
      </Button>

      <Search placeholder='搜索…' />
      <ThemeSwitch />
      <ConfigDrawer />

      <Button size='sm' asChild>
        <Link to='/plans'>
          <Plus className='size-4' />
          <span className='hidden sm:inline'>开始验收</span>
        </Link>
      </Button>
    </Header>
  )
}
