import { describe, expect, it } from 'vitest'
import { buildSessionUrl, readSessionFromUrl } from './session-url'

describe('hash-routed session URL helpers (#25)', () => {
  it('writes and clears session inside hash query without leaking to location.search', () => {
    const withSid = buildSessionUrl('s_123', 'http://localhost:5273/#/')
    expect(withSid).toBe('http://localhost:5273/#/?session=s_123')
    expect(readSessionFromUrl(withSid)).toBe('s_123')

    const cleared = buildSessionUrl('', withSid)
    expect(cleared).toBe('http://localhost:5273/#/')
    expect(readSessionFromUrl(cleared)).toBe('')
  })

  it('clears legacy location.search ?session= when resetting', () => {
    const cleared = buildSessionUrl(
      '',
      'http://localhost:5273/?session=stale_s#/?session=hash_s'
    )
    expect(cleared).toBe('http://localhost:5273/#/')
    expect(readSessionFromUrl(cleared)).toBe('')
  })
})
