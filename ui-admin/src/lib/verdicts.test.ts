// @vitest-environment node
import { describe, expect, it } from 'vitest'
import {
  basisLabel,
  expectationText,
  formatVerdictAt,
  isVerdictOutcome,
  outcomeLabel,
  outcomeOfStandardVerdict,
  subjectTitle,
  summarizeRollup,
} from './verdicts'

describe('outcomeOfStandardVerdict', () => {
  it('maps the standard vocabulary to the three verdict words', () => {
    expect(outcomeOfStandardVerdict('hit')).toBe('pass')
    expect(outcomeOfStandardVerdict('miss')).toBe('fail')
    expect(outcomeOfStandardVerdict('undecidable')).toBe('undecidable')
  })

  it('fails closed for unknown vocabulary (never silently "pass")', () => {
    expect(outcomeOfStandardVerdict('pass')).toBe('undecidable')
    expect(outcomeOfStandardVerdict('')).toBe('undecidable')
    expect(outcomeOfStandardVerdict('something-new')).toBe('undecidable')
  })
})

describe('labels', () => {
  it('always speaks three words', () => {
    expect(outcomeLabel('pass')).toBe('过')
    expect(outcomeLabel('fail')).toBe('不过')
    expect(outcomeLabel('undecidable')).toBe('判不了')
  })

  it('explains who judged', () => {
    expect(basisLabel('assertion')).toBe('机器断言')
    expect(basisLabel('standard')).toBe('标准库')
    expect(basisLabel('human')).toBe('人签字')
  })

  it('guards the outcome union at runtime', () => {
    expect(isVerdictOutcome('pass')).toBe(true)
    expect(isVerdictOutcome('hit')).toBe(false)
    expect(isVerdictOutcome(null)).toBe(false)
  })
})

describe('summarizeRollup', () => {
  it('does not call an empty workspace a pass', () => {
    expect(summarizeRollup(undefined)).toEqual({ label: '判不了', detail: '没有声明任何期望' })
    expect(summarizeRollup({ outcome: 'undecidable', total: 0, pass: 0, fail: 0, undecidable: 0 })).toEqual({
      label: '判不了',
      detail: '没有声明任何期望',
    })
  })

  it('counts outcomes honestly', () => {
    expect(summarizeRollup({ outcome: 'fail', total: 3, pass: 1, fail: 1, undecidable: 1 })).toEqual({
      label: '不过',
      detail: '3 条期望：1 过 · 1 不过 · 1 判不了',
    })
  })
})

describe('text helpers', () => {
  it('names a subject by operation, falling back to step', () => {
    expect(
      subjectTitle({ env_id: 'demo', operation: 'POST /api/orders', step_id: 'create_order' }),
    ).toBe('POST /api/orders')
    expect(subjectTitle({ env_id: 'demo', operation: '', step_id: 'probe' })).toBe('probe')
    expect(subjectTitle({ env_id: '', operation: '', step_id: '' })).toBe('未命名对象')
  })

  it('renders an expectation in one line', () => {
    expect(expectationText({ target: 'status', op: 'eq', expected: 201 })).toBe('status eq 201')
    expect(expectationText({ target: 'standard', op: 'hit', expected: '订单列表返回 200' })).toContain('订单列表')
  })

  it('formats an ISO timestamp but never invents one', () => {
    expect(formatVerdictAt('')).toBe('—')
    expect(formatVerdictAt('not-a-date')).toBe('not-a-date')
    expect(formatVerdictAt('2026-12-06T03:00:00Z')).not.toBe('—')
  })
})
