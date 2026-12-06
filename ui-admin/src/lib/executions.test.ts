// @vitest-environment node
import { describe, expect, it } from 'vitest'
import type { RunRow, TestRun } from './jagent'
import { executionStatusLabel, mergeExecutions, verdictLabel } from './executions'

const run = (id: string, at: string, testVerdict = ''): RunRow => ({
  run_id: id,
  status: 'completed',
  summary: '执行完成：2/2 步',
  updated_seq: 10,
  at,
  test_verdict: testVerdict,
})

const testRun = (id: string, at: string): TestRun => ({
  test_run_id: id,
  plan_id: 'plan_1',
  plan_version: 1,
  env_id: 'demo',
  status: 'failed',
  started_at: at,
  finished_at: at,
  duration_ms: 1200,
  results: [],
})

describe('mergeExecutions', () => {
  it('puts both sources in one list with a kind label', () => {
    const rows = mergeExecutions([run('run_a', '2026-12-06T03:00:00Z')], [testRun('tr_b', '2026-12-06T04:00:00Z')])
    expect(rows.map((row) => row.kindLabel)).toEqual(['检查项', '对话'])
    expect(rows[0].href).toBe('/test-runs')
    expect(rows[1].href).toBe('/runs/run_a')
  })

  it('sorts newest first across both sources', () => {
    const rows = mergeExecutions(
      [run('run_old', '2026-12-05T03:00:00Z'), run('run_new', '2026-12-06T09:00:00Z')],
      [testRun('tr_mid', '2026-12-06T04:00:00Z')],
    )
    expect(rows.map((row) => row.id)).toEqual(['run_new', 'tr_mid', 'run_old'])
  })

  it('does not invent a time when the source has none', () => {
    const rows = mergeExecutions([{ ...run('run_x', ''), at: undefined }], [])
    expect(rows[0].at).toBe('')
  })

  it('uses different words for lifecycle and test verdict', () => {
    expect(executionStatusLabel('chat', 'completed')).toBe('完成')
    expect(executionStatusLabel('chat', 'failed')).toBe('失败')
    expect(executionStatusLabel('check', 'passed')).toBe('通过')
    expect(executionStatusLabel('check', 'failed')).toBe('未通过')
  })

  it('keeps execution and verdict as separate columns', () => {
    const [row] = mergeExecutions([run('run_a', '2026-12-06T03:00:00Z', 'failed')], [])
    expect(row.execution).toBe('完成')
    expect(row.verdict).toBe('failed')
    expect(verdictLabel(row.verdict)).toBe('未通过')
  })

  it('never turns a completed run without a report into a pass', () => {
    const [row] = mergeExecutions([run('run_a', '2026-12-06T03:00:00Z')], [])
    expect(row.execution).toBe('完成')
    expect(row.verdict).toBe('')
    expect(verdictLabel(row.verdict)).toBe('—')
  })

  it('treats a check-item run as already executed with its own verdict', () => {
    const [row] = mergeExecutions([], [testRun('tr_b', '2026-12-06T04:00:00Z')])
    expect(row.execution).toBe('跑完')
    expect(verdictLabel(row.verdict)).toBe('未通过')
  })
})
