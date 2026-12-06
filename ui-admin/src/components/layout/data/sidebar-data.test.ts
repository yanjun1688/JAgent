// @vitest-environment node
import { describe, expect, it } from 'vitest'
import { navGroups } from './sidebar-data'

/**
 * 信息架构回归：导航回答"我要干什么"，不是"系统里有什么"。
 *
 * 约束来自真实反馈：8 个平级入口里同时有"结论 / 运行 / 测试结果"，
 * 用户不知道从哪开始。这里把"一个主路径 + 一个执行入口"钉成测试。
 */

const group = (title: string) => navGroups.find((item) => item.title === title)
const titlesOf = (title: string) => group(title)?.items.map((item) => item.title) ?? []

function childUrls(groupTitle: string, itemTitle: string): string[] {
  const item = group(groupTitle)?.items.find((entry) => entry.title === itemTitle)
  if (!item || !('items' in item) || !item.items) return []
  return item.items.map((child) => String(child.url))
}

describe('sidebar information architecture', () => {
  it('keeps four top-level groups, in the order users work', () => {
    expect(navGroups.map((item) => item.title)).toEqual(['验收', '测试资产', '助手', '系统'])
  })

  it('puts the conclusion first: the product delivers a verdict', () => {
    expect(titlesOf('验收')[0]).toBe('结论')
    expect(group('验收')?.items[0].url).toBe('/verdicts')
  })

  it('has exactly one execution entry with two child records', () => {
    expect(childUrls('验收', '执行')).toEqual(['/runs', '/test-runs'])
    expect(titlesOf('验收')).toEqual(['结论', '执行'])
  })

  it('stops using the two ambiguous top-level words', () => {
    const topLevel = navGroups.flatMap((item) => item.items.map((entry) => entry.title))
    expect(topLevel).not.toContain('运行')
    expect(topLevel).not.toContain('测试结果')
  })

  it('groups the inputs under test assets, including AI exploration', () => {
    expect(titlesOf('测试资产')).toEqual(['API 文档', '测试计划', '标准库', 'AI 找场景'])
  })

  it('keeps chat as an assistant, not a product line', () => {
    expect(titlesOf('助手')).toEqual(['任务'])
  })

  it('keeps configuration in one place', () => {
    expect(titlesOf('系统')).toEqual(['被测环境', '知识档案', '技能', '日志', '设置'])
  })
})
