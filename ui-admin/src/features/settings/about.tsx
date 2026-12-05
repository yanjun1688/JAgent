import { useQuery } from '@tanstack/react-query'
import { Info, Server, Target } from 'lucide-react'
import { api } from '@/lib/jagent'
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from '@/components/ui/card'

export function SettingsAbout() {
  const health = useQuery({ queryKey: ['health'], queryFn: () => api.health() })
  const environments = useQuery({
    queryKey: ['environments'],
    queryFn: () => api.listEnvironments(),
    staleTime: 30_000,
  })
  const standards = useQuery({
    queryKey: ['standards'],
    queryFn: () => api.listStandards(),
    staleTime: 30_000,
  })

  const apiBase = (import.meta.env.VITE_API_BASE as string | undefined) || window.location.origin

  return (
    <div className='w-full space-y-4'>
      <div>
        <h2 className='text-lg font-semibold'>关于</h2>
        <p className='text-sm text-muted-foreground'>
          本地单用户工作区；没有登录、用户与权限。
        </p>
      </div>

      <div className='grid gap-3 sm:grid-cols-2 xl:grid-cols-4'>
        <InfoCard
          title='服务'
          value={health.isSuccess ? '在线' : health.isError ? '离线' : '检查中'}
          hint={apiBase}
          icon={Info}
        />
        <InfoCard
          title='环境'
          value={environments.data?.environments.length ?? '—'}
          hint='被测目标档案'
          icon={Server}
        />
        <InfoCard
          title='标准'
          value={standards.data?.standards.length ?? '—'}
          hint='判定标准'
          icon={Target}
        />
        <InfoCard title='前端' value='0.1.0' hint='shadcn-admin 基座' icon={Info} />
      </div>

      <Card>
        <CardHeader>
          <CardTitle className='text-base'>工作区说明</CardTitle>
          <CardDescription>这些信息来自本地运行时，不在浏览器里配置。</CardDescription>
        </CardHeader>
        <CardContent className='space-y-2 text-sm text-muted-foreground'>
          <p>事件流是唯一真相；标准与运行结论都由后端投影。前台只读与展示，不改判定语义。</p>
          <p>凭据只存在服务端数据根；环境页永远显示掩码，编辑时需重新填写。</p>
          <p>单用户本地工具：没有账号、角色与多租户；团队协作通过导出与报告承载。</p>
        </CardContent>
      </Card>
    </div>
  )
}

function InfoCard({
  title,
  value,
  hint,
  icon: Icon,
}: {
  title: string
  value: string | number
  hint: string
  icon: React.ComponentType<{ className?: string }>
}) {
  return (
    <Card>
      <CardHeader className='flex flex-row items-center justify-between space-y-0 pb-2'>
        <CardTitle className='text-sm font-medium'>{title}</CardTitle>
        <Icon className='size-4 text-muted-foreground' />
      </CardHeader>
      <CardContent>
        <div className='text-xl font-bold'>{value}</div>
        <p className='truncate text-xs text-muted-foreground'>{hint}</p>
      </CardContent>
    </Card>
  )
}
