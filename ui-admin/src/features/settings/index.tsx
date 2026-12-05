import { Outlet } from '@tanstack/react-router'
import { Info, Palette } from 'lucide-react'
import { Separator } from '@/components/ui/separator'
import { Main } from '@/components/layout/main'
import { AppHeader } from '@/components/layout/app-header'
import { SidebarNav } from './components/sidebar-nav'

const sidebarNavItems = [
  { title: '外观', href: '/settings/appearance', icon: <Palette size={18} /> },
  { title: '关于', href: '/settings/about', icon: <Info size={18} /> },
]

export function Settings() {
  return (
    <>
      <AppHeader />
      <Main fixed>
        <div className='space-y-0.5'>
          <h1 className='text-2xl font-bold tracking-tight md:text-3xl'>设置</h1>
          <p className='text-muted-foreground'>外观与本地工作区信息。</p>
        </div>
        <Separator className='my-4 lg:my-6' />
        <div className='flex flex-1 flex-col space-y-2 overflow-hidden lg:flex-row lg:space-y-0 lg:space-x-12'>
          <aside className='top-0 lg:sticky lg:w-1/5'>
            <SidebarNav items={sidebarNavItems} />
          </aside>
          <div className='flex w-full overflow-y-hidden p-1'>
            <Outlet />
          </div>
        </div>
      </Main>
    </>
  )
}
