import { describe, expect, it } from 'vitest'
import { render } from 'vitest-browser-react'
import { userEvent } from 'vitest/browser'
import type { DeliveryDocumentView } from '@/lib/jagent'
import { DeliveryDocuments } from './delivery-documents'

function document(
  overrides: Partial<DeliveryDocumentView> = {}
): DeliveryDocumentView {
  return {
    path: 'apifox_report.md',
    content:
      '# Apifox 接口清单\n\n| ID | 方法 | 路径 |\n|---|---|---|\n| 1 | GET | /ping |\n',
    mime: 'text/markdown; charset=utf-8',
    language: 'markdown',
    bytes: 97270,
    ...overrides,
  }
}

describe('DeliveryDocuments', () => {
  it('renders Markdown content and toggles to raw source', async () => {
    const screen = await render(<DeliveryDocuments documents={[document()]} />)

    await expect
      .element(screen.getByRole('heading', { name: 'Apifox 接口清单' }))
      .toBeInTheDocument()
    await expect.element(screen.getByRole('table')).toBeInTheDocument()
    await expect
      .element(screen.getByRole('button', { name: '下载 apifox_report.md' }))
      .toBeInTheDocument()

    await userEvent.click(screen.getByRole('button', { name: '源文' }))

    const source = await screen.getByTestId('delivery-document-text').element()
    expect(source.textContent).toContain('| ID | 方法 | 路径 |')
    expect(source.textContent).toContain('| 1 | GET | /ping |')
  })

  it('formats JSON for preview and shows original source on toggle', async () => {
    const json = document({
      path: 'result.json',
      content: '{"ok":true,"items":[1,2]}',
      mime: 'application/json',
      language: 'json',
      bytes: 32,
    })
    const screen = await render(<DeliveryDocuments documents={[json]} />)

    let preview = await screen.getByTestId('delivery-document-text').element()
    expect(preview.textContent).toContain('"ok": true')
    expect(preview.textContent).toContain('"items": [')

    await userEvent.click(screen.getByRole('button', { name: '源文' }))
    preview = await screen.getByTestId('delivery-document-text').element()
    expect(preview.textContent).toBe(json.content)
  })
})
