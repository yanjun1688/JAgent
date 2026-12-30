import { createFileRoute } from '@tanstack/react-router'

export const Route = createFileRoute('/_authenticated/ops/')({
  component: OpsPlaceholder,
})

function OpsPlaceholder() {
  return (
    <div className='p-6'>
      <h1 className='text-2xl font-semibold'>运维中心</h1>
      <p className='text-muted-foreground mt-2 text-sm'>
        AIOps 服务目录、Runbook 审批与故障调查工作台正在初始化。
      </p>
    </div>
  )
}
