import { useEffect, useState } from 'react'
import { describe, expect, it } from 'vitest'
import { render } from 'vitest-browser-react'
import { ApprovalCountdown } from './approval-countdown'

function CountdownHarness({
  expiresAt,
  onFired,
}: {
  expiresAt: number
  onFired: () => void
}) {
  const [tick, setTick] = useState(0)

  useEffect(() => {
    const id = window.setTimeout(() => setTick(1), 150)
    return () => window.clearTimeout(id)
  }, [])

  return (
    <div data-tick={tick}>
      <ApprovalCountdown expiresAt={expiresAt} onExpire={() => onFired()} />
    </div>
  )
}

describe('ApprovalCountdown (F1)', () => {
  it('fires onExpire exactly once even when parent re-renders with inline callback', async () => {
    let calls = 0
    const expiresAt = Date.now() / 1000 + 0.45
    const screen = await render(
      <CountdownHarness expiresAt={expiresAt} onFired={() => (calls += 1)} />
    )

    await expect.element(screen.getByText(/剩余|已超时/)).toBeInTheDocument()

    await new Promise((resolve) => window.setTimeout(resolve, 1600))
    expect(calls).toBe(1)
  })
})
