import { afterEach, describe, expect, it, vi } from 'vitest'
import { api } from './jagent'

describe('api.chatStream SSE framing (F4)', () => {
  const originalFetch = globalThis.fetch

  afterEach(() => {
    globalThis.fetch = originalFetch
  })

  it('handles CRLF split across chunk boundaries and flushes trailing frame at EOF', async () => {
    const encoder = new TextEncoder()
    const streamChunks = [
      encoder.encode('event: delta\r\ndata: {"text":"你"}\r'),
      encoder.encode('\n\r\nevent: delta\r\ndata: {"text":"好"}\r\n\r\n'),
      encoder.encode(
        'event: reply\r\ndata: {"run_id":"req_f4","status":"completed","message":"你好"}\r\n\r\nevent: done\r\ndata: {"ok":true}'
      ),
    ]

    const stream = new ReadableStream<Uint8Array>({
      start(controller) {
        for (const chunk of streamChunks) {
          controller.enqueue(chunk)
        }
        controller.close()
      },
    })

    globalThis.fetch = vi.fn(async () => {
      return new Response(stream, {
        status: 200,
        headers: { 'Content-Type': 'text/event-stream' },
      })
    }) as typeof fetch

    const deltas: string[] = []
    const reply = await api.chatStream('hi', undefined, '', {
      onDelta: (chunk: string) => deltas.push(chunk),
    })

    expect(deltas).toEqual(['你', '好'])
    expect(reply?.run_id).toBe('req_f4')
    expect(reply?.message).toBe('你好')
  })
})
