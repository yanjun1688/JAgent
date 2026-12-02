import type { ReactNode } from 'react'

/**
 * 极小的 markdown 渲染：只支持一页结论/证据包实际用到的四种标记
 * （`#`/`##`/`###` 标题、`-` 列表、`**粗体**`、空行分段）。
 *
 * 不引入解析库：这些文本由仓库自己的代码生成，格式封闭；渲染成文本节点，
 * 不用 dangerouslySetInnerHTML。
 */
function inline(text: string, keyPrefix: string): ReactNode[] {
  return text.split('**').map((part, index) =>
    index % 2 === 1 ? <strong key={`${keyPrefix}-${index}`} className="font-semibold text-text-primary">{part}</strong> : part,
  )
}

export function MarkdownLite({ text }: { text: string }) {
  const blocks: ReactNode[] = []
  let bullets: string[] = []

  const flushBullets = () => {
    if (bullets.length === 0) return
    blocks.push(
      <ul key={`ul-${blocks.length}`} className="list-disc space-y-1 pl-5 text-sm leading-6 text-text-secondary">
        {bullets.map((item, index) => (
          <li key={`li-${index}`}>{inline(item, `li-${blocks.length}-${index}`)}</li>
        ))}
      </ul>,
    )
    bullets = []
  }

  text.split(/\r?\n/).forEach((raw, lineIndex) => {
    const line = raw.trim()
    if (!line) {
      flushBullets()
      return
    }
    if (line.startsWith('- ')) {
      bullets.push(line.slice(2))
      return
    }
    flushBullets()
    if (line.startsWith('### ')) {
      blocks.push(
        <h3 key={`h3-${lineIndex}`} className="text-sm font-semibold text-text-primary">
          {inline(line.slice(4), `h3-${lineIndex}`)}
        </h3>,
      )
    } else if (line.startsWith('## ')) {
      blocks.push(
        <h2 key={`h2-${lineIndex}`} className="text-base font-semibold text-text-primary">
          {inline(line.slice(3), `h2-${lineIndex}`)}
        </h2>,
      )
    } else if (line.startsWith('# ')) {
      blocks.push(
        <h1 key={`h1-${lineIndex}`} className="text-lg font-semibold text-text-primary">
          {inline(line.slice(2), `h1-${lineIndex}`)}
        </h1>,
      )
    } else {
      blocks.push(
        <p key={`p-${lineIndex}`} className="text-sm leading-6 text-text-primary">
          {inline(line, `p-${lineIndex}`)}
        </p>,
      )
    }
  })
  flushBullets()

  return <div className="space-y-3">{blocks}</div>
}
