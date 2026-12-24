import { useState } from 'react'
import { Check, Copy } from 'lucide-react'
import ReactMarkdown from 'react-markdown'
import remarkGfm from 'remark-gfm'
import { cn } from '@/lib/utils'

function CodeBlock({ lang, code }: { lang: string; code: string }) {
  const [copied, setCopied] = useState(false)

  function copy() {
    void navigator.clipboard.writeText(code).then(() => {
      setCopied(true)
      window.setTimeout(() => setCopied(false), 1500)
    })
  }

  return (
    <div className='my-2.5 overflow-hidden rounded-lg border bg-muted/40'>
      <div className='flex items-center justify-between border-b bg-muted/60 px-3 py-1.5 text-[11px] text-muted-foreground'>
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

export function MarkdownContent({
  content,
  className,
}: {
  content: string
  className?: string
}) {
  return (
    <div
      className={cn(
        'text-sm leading-7 text-foreground [&>*:first-child]:mt-0 [&>*:last-child]:mb-0',
        className
      )}
    >
      <ReactMarkdown
        remarkPlugins={[remarkGfm]}
        components={{
          h1: ({ children }) => (
            <h1 className='mt-4 mb-2 border-b pb-1 text-lg font-semibold tracking-tight'>
              {children}
            </h1>
          ),
          h2: ({ children }) => (
            <h2 className='mt-4 mb-1.5 text-base font-semibold tracking-tight'>
              {children}
            </h2>
          ),
          h3: ({ children }) => (
            <h3 className='mt-3 mb-1 text-sm font-semibold'>{children}</h3>
          ),
          h4: ({ children }) => (
            <h4 className='mt-2.5 mb-1 text-sm font-medium'>{children}</h4>
          ),
          p: ({ children }) => (
            <p className='my-2 leading-7 break-words'>{children}</p>
          ),
          ul: ({ children }) => (
            <ul className='my-2 list-disc space-y-1 pl-5'>{children}</ul>
          ),
          ol: ({ children }) => (
            <ol className='my-2 list-decimal space-y-1 pl-5'>{children}</ol>
          ),
          li: ({ children }) => <li className='leading-6'>{children}</li>,
          blockquote: ({ children }) => (
            <blockquote className='my-2.5 border-l-2 border-primary/40 pl-3 text-muted-foreground italic'>
              {children}
            </blockquote>
          ),
          hr: () => <hr className='my-3 border-border' />,
          a: ({ href, children }) => (
            <a
              href={href}
              target='_blank'
              rel='noopener noreferrer'
              className='text-primary underline underline-offset-4 hover:opacity-80'
            >
              {children}
            </a>
          ),
          table: ({ children }) => (
            <div className='my-2.5 overflow-x-auto rounded-lg border'>
              <table className='w-full border-collapse text-left text-xs'>
                {children}
              </table>
            </div>
          ),
          thead: ({ children }) => (
            <thead className='bg-muted/60'>{children}</thead>
          ),
          th: ({ children }) => (
            <th className='border-b px-3 py-2 font-semibold'>{children}</th>
          ),
          td: ({ children }) => (
            <td className='border-b px-3 py-2 align-top last:border-b-0'>
              {children}
            </td>
          ),
          pre: ({ children }) => <>{children}</>,
          code: ({ className: codeClass, children }) => {
            const raw = String(children).replace(/\n$/, '')
            const match = /language-([\w-]+)/.exec(codeClass ?? '')
            const isBlock = Boolean(match) || raw.includes('\n')
            if (isBlock) {
              return <CodeBlock lang={match?.[1] ?? ''} code={raw} />
            }
            return (
              <code className='rounded bg-muted px-1.5 py-0.5 font-mono text-[0.85em]'>
                {children}
              </code>
            )
          },
        }}
      >
        {content}
      </ReactMarkdown>
    </div>
  )
}
