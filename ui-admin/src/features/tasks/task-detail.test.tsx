import type { ReactNode } from 'react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { render } from 'vitest-browser-react'
import { DeveloperModeProvider } from '@/context/developer-mode-provider'
import { api } from '@/lib/jagent'
import { TaskDetail } from './task-detail'

vi.mock('@/components/layout/app-header', () => ({
  AppHeader: () => null,
}))

vi.mock('@tanstack/react-router', () => ({
  Link: ({ children }: { children: ReactNode }) => <a>{children}</a>,
}))

describe('TaskDetail cache sync (#29)', () => {
  afterEach(() => {
    vi.restoreAllMocks()
  })

  it('updates rendered messages when query cache refreshes instead of locking stale cache', async () => {
    vi.spyOn(api, 'listSessions').mockResolvedValue({ sessions: [] })
    const msgSpy = vi
      .spyOn(api, 'sessionMessages')
      .mockResolvedValueOnce({
        messages: [{ seq: 1, role: 'user', text: '旧消息', facts: '', at: 1 }],
      })
      .mockResolvedValueOnce({
        messages: [
          { seq: 1, role: 'user', text: '旧消息', facts: '', at: 1 },
          { seq: 2, role: 'agent', text: '新回复已到达', facts: '', at: 2 },
        ],
      })

    const qc = new QueryClient({
      defaultOptions: { queries: { retry: false } },
    })
    const screen = await render(
      <QueryClientProvider client={qc}>
        <DeveloperModeProvider>
          <TaskDetail sessionId='s_h29' />
        </DeveloperModeProvider>
      </QueryClientProvider>
    )

    await expect.element(screen.getByText('旧消息')).toBeInTheDocument()
    await qc.invalidateQueries({ queryKey: ['messages', 's_h29'] })
    await expect.element(screen.getByText('新回复已到达')).toBeInTheDocument()
    expect(msgSpy).toHaveBeenCalledTimes(2)
  })
})
