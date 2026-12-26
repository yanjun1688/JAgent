import { AppHeader } from '@/components/layout/app-header'
import { Main } from '@/components/layout/main'
import { PageHeader } from '@/components/page-header'
import { SkillsTab } from './skills-tab'

export function Skills() {
  return (
    <>
      <AppHeader />
      <Main fluid className='flex flex-1 flex-col gap-4'>
        <PageHeader
          title='技能（Skills）'
          description='可复用的任务执行 SOP。命中触发词时自动注入规划与推荐能力，也可以一键带入工作台使用。'
        />
        <SkillsTab />
      </Main>
    </>
  )
}
