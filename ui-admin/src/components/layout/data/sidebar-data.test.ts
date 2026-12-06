// @vitest-environment node
import { describe, expect, it } from 'vitest'
import { navGroups } from './sidebar-data'

/**
 * 信息架构回归：导航回答"我要干什么"，不是"系统里有什么"。
 *
 * 约束来自真实反馈：8 个平级入口里同时有"结论 / 运行 / 测试结果 / 探索 / 任务"，
 * 用户不知道从哪开始。这里把"一条直线 + 五个词"钉成测试。
 */

const group = (title: string) => navGroups.find((item) => item.title === title)
const titlesOf = (title: string) => group(title)?.items.map((item) => item.title) ?? []

describe('sidebar information architecture', () => {
  it('keeps four groups, in the order users work', () => {
    expect(navGroups.map((item) => item.title)).toEqual(['对话', '验收', '准备', '系统'])
  })

  it('opens on the conversation: the only entry', () => {
    expect(titlesOf('对话')).toEqual(['对话', '历史'])
    expect(group('对话')?.items[0].url).toBe('/')
  })

  it('follows the flow: document first, then check items', () => {
    expect(titlesOf('准备')).toEqual(['接口文档', '检查项'])
  })

  it('never brings back the ambiguous words as top-level entries', () => {
    const topLevel = navGroups.flatMap((item) => item.items.map((entry) => entry.title))
    for (const word of ['运行', '测试结果', '测试计划', 'API 文档', '测试资产', '探索', '任务']) {
      expect(topLevel).not.toContain(word)
    }
  })

  it('keeps the verdict page as a secondary destination', () => {
    expect(titlesOf('验收')).toEqual(['验收'])
    expect(group('验收')?.items[0].url).toBe('/verdicts')
  })

  it('keeps configuration in one place', () => {
    expect(titlesOf('系统')).toEqual(['被测系统', '判定标准', '知识档案', '技能', '日志', '设置'])
  })
})
