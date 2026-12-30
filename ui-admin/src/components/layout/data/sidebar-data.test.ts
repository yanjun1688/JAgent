// @vitest-environment node
import { describe, expect, it } from 'vitest'
import { navGroups } from './sidebar-data'

const group = (title: string) => navGroups.find((item) => item.title === title)
const titlesOf = (title: string) =>
  group(title)?.items.map((item) => item.title) ?? []

describe('sidebar information architecture', () => {
  it('keeps two groups: core and system', () => {
    expect(navGroups.map((item) => item.title)).toEqual(['核心', '系统'])
  })

  it('exposes API testing and AIOps core navigation', () => {
    const core = titlesOf('核心')
    expect(core).toEqual([
      '总览',
      '运维中心',
      'API 验真',
      '执行记录',
      '观测与评测',
      '工具与 MCP'.replace('与 MCP', '与凭据'),
    ])
    expect(group('核心')?.items[0].url).toBe('/')
  })

  it('drops unrelated chat/memory/skills surfaces from navigation', () => {
    const topLevel = navGroups.flatMap((item) =>
      item.items.map((entry) => entry.title)
    )
    for (const word of ['技能', '长期记忆', '知识库', '多轮任务']) {
      expect(topLevel).not.toContain(word)
    }
  })

  it('keeps system configuration and logs in one place', () => {
    expect(titlesOf('系统')).toEqual(['运行日志', '设置'])
  })
})
