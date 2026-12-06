// @vitest-environment node
import { describe, expect, it } from 'vitest'
import { navGroups } from './sidebar-data'

/**
 * 信息架构回归：只有一条主链路，测试不再是并列的一堆页面。
 *
 * 约束来自真实反馈：界面上测试专用的东西太多、功能没有组成闭环。
 * 这里把"对话 + 资产 + 系统"钉成测试。
 */

const group = (title: string) => navGroups.find((item) => item.title === title)
const titlesOf = (title: string) => group(title)?.items.map((item) => item.title) ?? []

describe('sidebar information architecture', () => {
  it('keeps three groups: conversation, assets, system', () => {
    expect(navGroups.map((item) => item.title)).toEqual(['对话', '资产', '系统'])
  })

  it('opens on the conversation: the only entry', () => {
    expect(titlesOf('对话')).toEqual(['对话', '历史'])
    expect(group('对话')?.items[0].url).toBe('/')
  })

  it('keeps only the assets a single loop needs', () => {
    expect(titlesOf('资产')).toEqual(['接口文档', '判定标准', '知识档案'])
  })

  it('drops the test-specific pages from navigation', () => {
    const topLevel = navGroups.flatMap((item) => item.items.map((entry) => entry.title))
    for (const word of ['验收', '检查项', '记录', '运行', '测试结果', '测试计划', '探索', '任务', '标准库']) {
      expect(topLevel).not.toContain(word)
    }
  })

  it('keeps configuration in one place', () => {
    expect(titlesOf('系统')).toEqual(['被测系统', '技能', '日志', '设置'])
  })
})
