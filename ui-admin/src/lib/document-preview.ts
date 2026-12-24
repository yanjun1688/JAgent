import type { DeliveryDocumentView } from './jagent'

export type DocumentPreviewKind = 'markdown' | 'json' | 'code' | 'text'

const MARKDOWN_LANGUAGES = new Set(['markdown', 'md'])
const TEXT_LANGUAGES = new Set(['text', 'plain', 'plaintext', 'csv'])

export function documentPreviewKind(
  document: DeliveryDocumentView
): DocumentPreviewKind {
  const language = document.language.trim().toLowerCase()
  if (MARKDOWN_LANGUAGES.has(language) || document.mime.includes('markdown')) {
    return 'markdown'
  }
  if (language === 'json' || document.mime.includes('json')) return 'json'
  if (language && !TEXT_LANGUAGES.has(language)) return 'code'
  return 'text'
}

/** Pretty-print JSON for the formatted view; source view always gets the original text. */
export function formatDocumentPreview(document: DeliveryDocumentView): string {
  if (documentPreviewKind(document) !== 'json') return document.content
  try {
    return JSON.stringify(JSON.parse(document.content), null, 2)
  } catch {
    return document.content
  }
}

export function formatDocumentBytes(bytes: number): string {
  if (!Number.isFinite(bytes) || bytes < 0) return '—'
  if (bytes < 1024) return `${bytes} B`
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`
}
