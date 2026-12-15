import { Fragment, useState, type ReactNode } from 'react'
import { Check, Copy } from 'lucide-react'
import { cn } from '@/lib/utils'

function renderInline(text: string): ReactNode[] {
  const tokens: ReactNode[] = []
  const pattern = /(\*\*[^*]+\*\*|`[^`]+`|\[[^\]]+\]\(https?:\/\/[^)\s]+\))/g
  let lastIdx = 0
  let match: RegExpExecArray | null
  let key = 0

  while ((match = pattern.exec(text)) !== null) {
    if (match.index > lastIdx) {
      tokens.push(text.slice(lastIdx, match.index))
    }
    const raw = match[0]
    if (raw.startsWith('**') && raw.endsWith('**')) {
      tokens.push(
        <strong key={key++} className='font-semibold'>
          {raw.slice(2, -2)}
        </strong>
      )
    } else if (raw.startsWith('`') && raw.endsWith('`')) {
      tokens.push(
        <code
          key={key++}
          className='rounded bg-muted px-1 py-0.5 font-mono text-[0.85em]'
        >
          {raw.slice(1, -1)}
        </code>
      )
    } else if (raw.startsWith('[')) {
      const sep = raw.indexOf('](')
      const label = raw.slice(1, sep)
      const href = raw.slice(sep + 2, -1)
      tokens.push(
        <a
          key={key++}
          href={href}
          target='_blank'
          rel='noopener noreferrer'
          className='text-primary underline underline-offset-4 hover:opacity-80'
        >
          {label}
        </a>
      )
    }
    lastIdx = match.index + raw.length
  }

  if (lastIdx < text.length) {
    tokens.push(text.slice(lastIdx))
  }
  return tokens
}

function CodeBlock({ lang, code }: { lang: string; code: string }) {
  const [copied, setCopied] = useState(false)

  function copy() {
    void navigator.clipboard.writeText(code).then(() => {
      setCopied(true)
      window.setTimeout(() => setCopied(false), 1500)
    })
  }

  return (
    <div className='my-2 overflow-hidden rounded-md border bg-muted/40'>
      <div className='flex items-center justify-between border-b bg-muted/60 px-3 py-1 text-[11px] text-muted-foreground'>
        <span className='font-mono'>{lang || 'text'}</span>
        <button
          type='button'
          onClick={copy}
          className='inline-flex items-center gap-1 hover:text-foreground'
        >
          {copied ? (
            <>
              <Check className='size-3' />
              已复制
            </>
          ) : (
            <>
              <Copy className='size-3' />
              复制
            </>
          )}
        </button>
      </div>
      <pre className='overflow-x-auto p-3 font-mono text-xs leading-5'>
        <code>{code}</code>
      </pre>
    </div>
  )
}

function splitTableRow(line: string): string[] {
  const trimmed = line.trim().replace(/^\|/, '').replace(/\|$/, '')
  return trimmed.split('|').map((cell) => cell.trim())
}

function isTableSeparator(line: string): boolean {
  const trimmed = line.trim()
  return /^\|?(\s*:?-+:?\s*\|)+\s*:?-+:?\s*\|?$/.test(trimmed)
}

export function MarkdownContent({
  content,
  className,
}: {
  content: string
  className?: string
}) {
  const lines = content.replace(/\r\n/g, '\n').split('\n')
  const blocks: ReactNode[] = []
  let i = 0
  let key = 0

  while (i < lines.length) {
    const line = lines[i]

    if (line.trim().startsWith('```')) {
      const lang = line.trim().slice(3).trim()
      const codeLines: string[] = []
      i += 1
      while (i < lines.length && !lines[i].trim().startsWith('```')) {
        codeLines.push(lines[i])
        i += 1
      }
      i += 1
      blocks.push(<CodeBlock key={key++} lang={lang} code={codeLines.join('\n')} />)
      continue
    }

    if (
      line.includes('|') &&
      i + 1 < lines.length &&
      isTableSeparator(lines[i + 1])
    ) {
      const headers = splitTableRow(line)
      i += 2
      const rows: string[][] = []
      while (i < lines.length && lines[i].includes('|') && lines[i].trim()) {
        rows.push(splitTableRow(lines[i]))
        i += 1
      }
      blocks.push(
        <div key={key++} className='my-2 overflow-x-auto rounded-md border'>
          <table className='w-full border-collapse text-xs'>
            <thead className='bg-muted/60'>
              <tr>
                {headers.map((h, idx) => (
                  <th
                    key={idx}
                    className='border-b px-2.5 py-1.5 text-left font-medium'
                  >
                    {renderInline(h)}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {rows.map((r, rIdx) => (
                <tr key={rIdx} className='border-b last:border-b-0'>
                  {headers.map((_, cIdx) => (
                    <td key={cIdx} className='px-2.5 py-1.5 align-top'>
                      {renderInline(r[cIdx] ?? '')}
                    </td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )
      continue
    }

    const heading = /^(#{1,3})\s+(.+)$/.exec(line)
    if (heading) {
      const level = heading[1].length
      const cls =
        level === 1
          ? 'mt-3 mb-1.5 text-base font-semibold'
          : level === 2
            ? 'mt-2.5 mb-1 text-sm font-semibold'
            : 'mt-2 mb-1 text-sm font-medium'
      blocks.push(
        <p key={key++} className={cls}>
          {renderInline(heading[2])}
        </p>
      )
      i += 1
      continue
    }

    if (/^\s*[-*]\s+/.test(line)) {
      const items: string[] = []
      while (i < lines.length && /^\s*[-*]\s+/.test(lines[i])) {
        items.push(lines[i].replace(/^\s*[-*]\s+/, ''))
        i += 1
      }
      blocks.push(
        <ul key={key++} className='my-1.5 list-disc space-y-1 ps-5 text-sm'>
          {items.map((item, idx) => (
            <li key={idx} className='leading-6'>
              {renderInline(item)}
            </li>
          ))}
        </ul>
      )
      continue
    }

    if (/^\s*\d+\.\s+/.test(line)) {
      const items: string[] = []
      while (i < lines.length && /^\s*\d+\.\s+/.test(lines[i])) {
        items.push(lines[i].replace(/^\s*\d+\.\s+/, ''))
        i += 1
      }
      blocks.push(
        <ol key={key++} className='my-1.5 list-decimal space-y-1 ps-5 text-sm'>
          {items.map((item, idx) => (
            <li key={idx} className='leading-6'>
              {renderInline(item)}
            </li>
          ))}
        </ol>
      )
      continue
    }

    if (line.trim().startsWith('>')) {
      const quoteLines: string[] = []
      while (i < lines.length && lines[i].trim().startsWith('>')) {
        quoteLines.push(lines[i].trim().replace(/^>\s?/, ''))
        i += 1
      }
      blocks.push(
        <blockquote
          key={key++}
          className='my-1.5 border-s-2 border-muted-foreground/40 ps-3 text-sm text-muted-foreground'
        >
          {quoteLines.map((ql, idx) => (
            <Fragment key={idx}>
              {idx > 0 ? <br /> : null}
              {renderInline(ql)}
            </Fragment>
          ))}
        </blockquote>
      )
      continue
    }

    if (!line.trim()) {
      i += 1
      continue
    }

    const paraLines: string[] = []
    while (
      i < lines.length &&
      lines[i].trim() &&
      !lines[i].trim().startsWith('```') &&
      !/^(#{1,3})\s+/.test(lines[i]) &&
      !/^\s*[-*]\s+/.test(lines[i]) &&
      !/^\s*\d+\.\s+/.test(lines[i]) &&
      !lines[i].trim().startsWith('>')
    ) {
      paraLines.push(lines[i])
      i += 1
    }
    blocks.push(
      <p key={key++} className='text-sm leading-6 whitespace-pre-wrap'>
        {paraLines.map((pl, idx) => (
          <Fragment key={idx}>
            {idx > 0 ? '\n' : null}
            {renderInline(pl)}
          </Fragment>
        ))}
      </p>
    )
  }

  return <div className={cn('space-y-1.5', className)}>{blocks}</div>
}
