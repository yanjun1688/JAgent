/**
 * PES 契约里的纯展示/解析工具：不碰网络、不碰 DOM。
 *
 * 抽出来的理由有两个：
 * 1. "形状不确定"的地方只写一次——`plan.rejected.issues` 有两种来源
 *    （确定性校验 `{code, detail}`、引用校验 `{kind, detail}`），页面不该各猜一套；
 * 2. 不用起浏览器就能测：这些函数是纯的，`npm test` 里直接断言。
 */

/** 问题代码：两种形状统一成一行可显示的文字。 */
export function issueCode(issue: unknown): string {
  if (issue && typeof issue === 'object') {
    const record = issue as Record<string, unknown>
    return String(record.code ?? record.kind ?? 'issue')
  }
  return 'issue'
}

/** 问题说明：非字典（老事件里的纯字符串）也照原样显示。 */
export function issueDetail(issue: unknown): string {
  if (typeof issue === 'string') return issue
  if (issue && typeof issue === 'object') {
    const record = issue as Record<string, unknown>
    if (record.detail != null) return String(record.detail)
    return JSON.stringify(issue)
  }
  return String(issue ?? '')
}

/** 事件/投影里的 issues 一律按数组消费；不是数组就当成空（渲染层不该崩）。 */
export function issueList(issues: unknown): unknown[] {
  return Array.isArray(issues) ? issues : []
}

/** 写回正文是落账时的 JSON 字符串；解析失败就原样展示，不吞内容。 */
export function prettyPayload(payload: string): string {
  try {
    return JSON.stringify(JSON.parse(payload), null, 2)
  } catch {
    return payload
  }
}

/**
 * `/requests/{id}/writeback` 的 body：`target → 落账 JSON 字符串`。
 *
 * 空 body 当 `{}`（没有写回）；非 JSON 或非对象**直接抛**，由调用方转成
 * 可读错误——200 但 body 被网关改写时，静默返回空对象会骗人。
 */
export function parseWritebackBody(text: string): Record<string, string> {
  if (!text.trim()) return {}
  const parsed = JSON.parse(text) as unknown
  if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) {
    throw new Error('写回正文不是 JSON 对象')
  }
  return Object.fromEntries(
    Object.entries(parsed as Record<string, unknown>).map(
      ([target, payload]) => [
        target,
        typeof payload === 'string' ? payload : JSON.stringify(payload),
      ]
    )
  )
}
