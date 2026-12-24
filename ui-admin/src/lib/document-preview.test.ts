import { describe, expect, it } from 'vitest'
import {
  documentPreviewKind,
  formatDocumentBytes,
  formatDocumentPreview,
} from './document-preview'
import type { DeliveryDocumentView } from './jagent'

function document(
  overrides: Partial<DeliveryDocumentView> = {}
): DeliveryDocumentView {
  return {
    path: 'report.md',
    content: '# Report',
    mime: 'text/markdown; charset=utf-8',
    language: 'markdown',
    bytes: 8,
    ...overrides,
  }
}

describe('documentPreviewKind', () => {
  it('routes Markdown, JSON, code, and plain text to distinct renderers', () => {
    expect(documentPreviewKind(document())).toBe('markdown')
    expect(
      documentPreviewKind(
        document({
          path: 'result.json',
          content: '{}',
          mime: 'application/json',
          language: 'json',
        })
      )
    ).toBe('json')
    expect(
      documentPreviewKind(
        document({
          path: 'main.py',
          content: 'print(1)',
          mime: 'text/x-python; charset=utf-8',
          language: 'python',
        })
      )
    ).toBe('code')
    expect(
      documentPreviewKind(
        document({
          path: 'notes.txt',
          content: 'hello',
          mime: 'text/plain; charset=utf-8',
          language: 'text',
        })
      )
    ).toBe('text')
  })
})

describe('formatDocumentPreview', () => {
  it('pretty-prints JSON without changing Markdown', () => {
    const json = document({
      path: 'result.json',
      content: '{"ok":true,"items":[1,2]}',
      language: 'json',
      mime: 'application/json',
    })
    expect(formatDocumentPreview(json)).toBe(
      '{\n  "ok": true,\n  "items": [\n    1,\n    2\n  ]\n}'
    )
    expect(formatDocumentPreview(document())).toBe('# Report')
  })

  it('leaves malformed JSON intact', () => {
    const broken = document({ content: '{broken', language: 'json' })
    expect(formatDocumentPreview(broken)).toBe('{broken')
  })
})

describe('formatDocumentBytes', () => {
  it('formats readable sizes', () => {
    expect(formatDocumentBytes(900)).toBe('900 B')
    expect(formatDocumentBytes(97_270)).toBe('95.0 KB')
    expect(formatDocumentBytes(2 * 1024 * 1024)).toBe('2.0 MB')
  })
})
