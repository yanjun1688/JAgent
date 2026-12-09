import { Puzzle } from 'lucide-react'
import { AppHeader } from '@/components/layout/app-header'
import { Main } from '@/components/layout/main'
import { PageHeader } from '@/components/page-header'
import { EmptyState } from '@/components/empty-state'

/**
 * 技能页：PES 目前**没有**技能包这一层。
 *
 * 保留这个入口只是为了说明"能力从哪来"，而不是假装它能用。
 * 想加能力，走 MCP 服务（外部工具源）或能力清单里看到的内置能力。
 */
export function Skills() {
  return (
    <>
      <AppHeader />
      <Main fluid className='flex flex-1 flex-col gap-6'>
        <PageHeader
          title='技能（规划中）'
          description='技能 = 一组能力的预设组合。PES 现在用能力矩阵表达"会什么"，还没有技能包这一层。'
        />
        <EmptyState
          title='这一版没有技能包'
          description='要加能力：在「MCP 服务」里接入一个外部工具源，或到「能力清单」看现有能力的用途与槽位。技能包会在能力矩阵之上再做一层预设组合，届时才会启用这个页面。'
          icon={Puzzle}
        />
      </Main>
    </>
  )
}
