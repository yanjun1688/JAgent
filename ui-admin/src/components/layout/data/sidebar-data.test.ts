// @vitest-environment node
import { describe, expect, it } from 'vitest'
import { navGroups } from './sidebar-data'

/**
 * 信息架构回归：只剩 Agent 工作台入口，没有测试平台/产品面。
 */

const group = (title: string) => navGroups.find((item) => item.title === title)
const titlesOf = (title: string) =>
  group(title)?.items.map((item) => item.title) ?? []

describe('sidebar information architecture', () => {
  it('keeps four groups: conversation, runs, assets, system', () => {
    expect(navGroups.map((item) => item.title)).toEqual([
      '对话',
      '运行',
      '资产',
      '系统',
    ])
  })

  it('opens on the conversation: the only entry', () => {
    expect(titlesOf('对话')).toEqual(['对话', '历史'])
    expect(group('对话')?.items[0].url).toBe('/')
  })

  it('keeps run observation as a first-class view', () => {
    expect(titlesOf('运行')).toEqual(['运行'])
  })

  it('drops every test-platform surface from navigation', () => {
    const topLevel = navGroups.flatMap((item) =>
      item.items.map((entry) => entry.title)
    )
    for (const word of [
      '验收',
      '检查项',
      '记录',
      '测试结果',
      '测试计划',
      '探索',
      '任务',
      '标准库',
      '判定标准',
      '接口文档',
    ]) {
      expect(topLevel).not.toContain(word)
    }
  })

  it('keeps configuration in one place', () => {
    expect(titlesOf('系统')).toEqual(['技能（规划中）', '日志', '设置'])
  })
})
