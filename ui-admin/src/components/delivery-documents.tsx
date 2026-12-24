import { useMemo, useState } from 'react'
import { Download, FileText } from 'lucide-react'
import {
  documentPreviewKind,
  formatDocumentBytes,
  formatDocumentPreview,
} from '@/lib/document-preview'
import type { DeliveryDocumentView } from '@/lib/jagent'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { MarkdownContent } from '@/components/markdown-content'

function downloadDocument(document: DeliveryDocumentView) {
  const blob = new Blob([document.content], {
    type: document.mime || 'text/plain;charset=utf-8',
  })
  const url = URL.createObjectURL(blob)
  const link = window.document.createElement('a')
  link.href = url
  link.download = document.path.split('/').pop() || 'document.txt'
  link.click()
  window.setTimeout(() => URL.revokeObjectURL(url), 0)
}

function DocumentBody({
  document,
  source,
}: {
  document: DeliveryDocumentView
  source: boolean
}) {
  const kind = documentPreviewKind(document)
  if (!source && kind === 'markdown') {
    return <MarkdownContent content={document.content} />
  }
  const text = source ? document.content : formatDocumentPreview(document)
  return (
    <pre
      data-testid='delivery-document-text'
      className='overflow-x-auto p-4 font-mono text-xs leading-5 whitespace-pre'
      data-language={kind === 'markdown' ? 'markdown' : document.language}
    >
      <code>{text}</code>
    </pre>
  )
}

function DocumentCard({ document }: { document: DeliveryDocumentView }) {
  const [source, setSource] = useState(false)
  const kind = useMemo(() => documentPreviewKind(document), [document])
  return (
    <article
      data-testid='delivery-document'
      className='overflow-hidden rounded-xl border bg-background shadow-xs'
    >
      <header className='flex flex-wrap items-center gap-2 border-b bg-muted/40 px-3 py-2'>
        <FileText className='size-4 shrink-0 text-primary' />
        <span
          className='min-w-0 flex-1 truncate font-mono text-xs font-medium'
          title={document.path}
        >
          {document.path}
        </span>
        <Badge variant='outline' className='text-[10px]'>
          {document.language}
        </Badge>
        <span className='text-[11px] text-muted-foreground'>
          {formatDocumentBytes(document.bytes)}
        </span>
        <Button
          type='button'
          size='sm'
          variant={source ? 'secondary' : 'ghost'}
          className='h-7 px-2 text-xs'
          aria-pressed={source}
          onClick={() => setSource((current) => !current)}
        >
          {source ? '预览' : '源文'}
        </Button>
        <Button
          type='button'
          size='sm'
          variant='ghost'
          className='h-7 px-2 text-xs'
          aria-label={`下载 ${document.path}`}
          onClick={() => downloadDocument(document)}
        >
          <Download className='size-3.5' />
          下载
        </Button>
      </header>
      {document.truncated ? (
        <p className='border-b bg-amber-50/70 px-3 py-1.5 text-xs text-amber-800 dark:bg-amber-950/30 dark:text-amber-300'>
          内容为节选或已按交付上限截断，当前展示{' '}
          {formatDocumentBytes(document.bytes)}。
        </p>
      ) : null}
      <div
        className={
          kind === 'markdown' && !source
            ? 'max-h-[65vh] overflow-auto px-4 py-3'
            : 'max-h-[65vh] overflow-auto'
        }
      >
        <DocumentBody document={document} source={source} />
      </div>
    </article>
  )
}

export function DeliveryDocuments({
  documents,
}: {
  documents?: DeliveryDocumentView[]
}) {
  if (!documents?.length) return null
  const marks = documents.map(
    (document) => `${document.path}:${document.bytes}`
  )
  return (
    <div className='space-y-2 pt-1' data-documents={marks.join('|')}>
      {documents.map((document, index) => (
        <DocumentCard
          key={`${document.path}-${document.bytes}-${index}`}
          document={document}
        />
      ))}
    </div>
  )
}
