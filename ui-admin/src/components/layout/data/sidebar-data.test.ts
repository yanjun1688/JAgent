// @vitest-environment node
import { describe, expect, it } from 'vitest'
import { navGroups } from './sidebar-data'

/**
 * 信息架构回归：只剩统一工作台入口（/），没有多轮任务独立菜单与测试平台概念。
 */

const group = (title: string) => navGroups.find((item) => item.title === title)
const titlesOf = (title: string) =>
  group(title)?.items.map((item) => item.title) ?? []

describe('sidebar information architecture', () => {
  it('keeps two groups: core and system', () => {
    expect(navGroups.map((item) => item.title)).toEqual(['核心', '系统'])
  })

  it('keeps unified workbench as the single task/chat entry', () => {
    const core = titlesOf('核心')
    expect(core).toEqual([
      '工作台',
      '技能',
      '长期记忆',
      '执行记录',
      '观测与评测',
      '工具与 MCP',
    ])
    expect(group('核心')?.items[0].url).toBe('/')
    expect(core).not.toContain('多轮任务')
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

  it('keeps system configuration and logs in one place', () => {
    expect(titlesOf('系统')).toEqual(['运行日志', '设置'])
  })
})
