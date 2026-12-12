import { describe, expect, it } from 'vitest'
import {
  issueCode,
  issueDetail,
  issueList,
  parseWritebackBody,
  prettyPayload,
} from './pes-format'

describe('issueCode / issueDetail', () => {
  it('reads both issue shapes produced by plan.rejected', () => {
    expect(issueCode({ code: 'unknown_capability', detail: 'x' })).toBe(
      'unknown_capability'
    )
    expect(issueDetail({ code: 'unknown_capability', detail: 'x' })).toBe('x')
    expect(issueCode({ kind: 'reference', detail: 'y' })).toBe('reference')
    expect(issueDetail({ kind: 'reference', detail: 'y' })).toBe('y')
  })

  it('survives legacy string issues', () => {
    expect(issueCode('boom')).toBe('issue')
    expect(issueDetail('boom')).toBe('boom')
  })

  it('falls back to JSON for unknown object shapes', () => {
    expect(issueDetail({ foo: 1 })).toBe('{"foo":1}')
    expect(issueCode({ foo: 1 })).toBe('issue')
  })

  it('never treats a non-array as an issue list', () => {
    expect(issueList(undefined)).toEqual([])
    expect(issueList('code:detail')).toEqual([])
    expect(issueList([{ code: 'x' }])).toEqual([{ code: 'x' }])
  })
})

describe('prettyPayload', () => {
  it('pretty prints a nested JSON string', () => {
    expect(prettyPayload('{"a":1}')).toBe('{\n  "a": 1\n}')
  })

  it('keeps raw text when it is not JSON', () => {
    expect(prettyPayload('not json')).toBe('not json')
  })
})

describe('parseWritebackBody', () => {
  it('treats an empty body as "no writeback"', () => {
    expect(parseWritebackBody('')).toEqual({})
    expect(parseWritebackBody('  \n')).toEqual({})
  })

  it('keeps payload strings as strings and stringifies the rest', () => {
    const body = JSON.stringify({
      content_status: '{"ok":true}',
      other: { a: 1 },
    })
    expect(parseWritebackBody(body)).toEqual({
      content_status: '{"ok":true}',
      other: '{"a":1}',
    })
  })

  it('throws on HTML / array / null bodies instead of pretending there is no writeback', () => {
    expect(() => parseWritebackBody('<!doctype html>')).toThrow()
    expect(() => parseWritebackBody('[]')).toThrow()
    expect(() => parseWritebackBody('null')).toThrow()
  })
})
