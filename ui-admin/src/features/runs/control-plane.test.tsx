import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { describe, expect, it } from 'vitest'
import { render } from 'vitest-browser-react'
import type { ConsoleControl } from '@/lib/jagent'
import { ControlPlane } from './control-plane'

function controlWith(
  rejections: ConsoleControl['plan_rejections']
): ConsoleControl {
  return {
    stages: {},
    models_by_stage: {},
    revisions: [],
    decisions: [],
    writebacks: [],
    plan_attempts: [],
    plan_rejections: rejections,
    degraded: false,
  }
}

function renderPlane(control: ConsoleControl) {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  })
  return render(
    <QueryClientProvider client={client}>
      <ControlPlane runId='req_test' control={control} />
    </QueryClientProvider>
  )
}

describe('ControlPlane', () => {
  it('renders both rejection issue shapes (code and kind)', async () => {
    const screen = await renderPlane(
      controlWith([
        {
          attempt: 1,
          plan_hash: 'abc123',
          issues: [
            { code: 'unknown_capability', detail: 'no_such_capability' },
          ],
        },
        {
          attempt: 2,
          plan_hash: 'def456',
          issues: [{ kind: 'reference', detail: 't1.data.nope 不存在' }],
        },
      ])
    )

    await expect
      .element(screen.getByText('unknown_capability'))
      .toBeInTheDocument()
    await expect
      .element(screen.getByText('no_such_capability'))
      .toBeInTheDocument()
    await expect.element(screen.getByText('reference')).toBeInTheDocument()
    await expect.element(screen.getByText(/t1\.data\.nope/)).toBeInTheDocument()
  })

  it('renders replan rejections with plan_version', async () => {
    const screen = await renderPlane(
      controlWith([
        {
          attempt: null,
          plan_version: 2,
          plan_hash: 'def456',
          issues: [{ code: 'reference', detail: 't1.data.nope 不存在' }],
        },
      ])
    )

    await expect.element(screen.getByText(/v2 修订/)).toBeInTheDocument()
  })

  it('does not crash when an old event carries a non-array issues field', async () => {
    const screen = await renderPlane(
      controlWith([
        {
          attempt: 1,
          plan_hash: 'abc123',
          // 老事件可能把 issues 落成字符串；渲染层不该因此崩。
          issues: 'code:detail' as unknown as unknown[],
        },
      ])
    )

    await expect
      .element(screen.getByText('没有给出原因（老事件）。'))
      .toBeInTheDocument()
  })
})
