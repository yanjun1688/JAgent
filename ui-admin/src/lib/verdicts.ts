import type { VerdictBasis, VerdictOutcome, VerdictRollup, VerdictSubject } from './jagent'

/**
 * 结论的三个词。
 *
 * 系统里判断"对不对"曾经有五套词表（completed/failed、contract/execution_only、
 * hit/miss/undecidable、signed/rejected、passed/failed）。这里把边缘输入统一成
 * 三个词，未知词一律 fail-closed 到"判不了"——绝不能因为认不出就显示成"过"。
 */
export const OUTCOME_LABEL: Record<VerdictOutcome, string> = {
  pass: '过',
  fail: '不过',
  undecidable: '判不了',
}

export const BASIS_LABEL: Record<VerdictBasis, string> = {
  assertion: '机器断言',
  standard: '标准库',
  human: '人签字',
}

const OUTCOME_TONE: Record<VerdictOutcome, string> = {
  pass: 'border-emerald-200 bg-emerald-50 text-emerald-700 dark:border-emerald-900 dark:bg-emerald-950 dark:text-emerald-300',
  fail: 'border-red-200 bg-red-50 text-red-700 dark:border-red-900 dark:bg-red-950 dark:text-red-300',
  undecidable: 'border-amber-200 bg-amber-50 text-amber-700 dark:border-amber-900 dark:bg-amber-950 dark:text-amber-300',
}

export function isVerdictOutcome(value: unknown): value is VerdictOutcome {
  return value === 'pass' || value === 'fail' || value === 'undecidable'
}

/**
 * 标准库求值词表（hit/miss/undecidable）→ 三个词。
 *
 * 这是唯一一处"翻译"，后端 `/api/runs/{id}/standards` 仍返回原词表；
 * 认不出的值判"判不了"（历史 bug：前端只认 pass/fail，导致全部显示待确认）。
 */
export function outcomeOfStandardVerdict(raw?: string | null): VerdictOutcome {
  if (raw === 'hit') return 'pass'
  if (raw === 'miss') return 'fail'
  return 'undecidable'
}

export function outcomeLabel(outcome?: string | null): string {
  return isVerdictOutcome(outcome) ? OUTCOME_LABEL[outcome] : '判不了'
}

export function outcomeTone(outcome?: string | null): string {
  return isVerdictOutcome(outcome) ? OUTCOME_TONE[outcome] : OUTCOME_TONE.undecidable
}

export function basisLabel(basis?: string | null): string {
  if (basis === 'assertion' || basis === 'standard' || basis === 'human') {
    return BASIS_LABEL[basis]
  }
  return basis || '未知来源'
}

/** 一条结论属于谁：优先接口，其次步骤。 */
export function subjectTitle(subject?: Partial<VerdictSubject> | null): string {
  const operation = subject?.operation?.trim()
  if (operation) return operation
  const step = subject?.step_id?.trim()
  if (step) return step
  return '未命名对象'
}

/** 期望的一行说法：机器断言 / 标准 / 步级兜底。 */
export function expectationText(
  expectation?: { target?: unknown; op?: unknown; expected?: unknown } | null,
): string {
  if (!expectation) return '—'
  const target = String(expectation.target ?? '')
  const op = String(expectation.op ?? '')
  const expected = expectation.expected
  if (target === 'standard') {
    return `标准：${expected == null ? op : String(expected)}`
  }
  if (target === 'step') return '至少一条断言'
  if (expected === undefined) return `${target} ${op}`.trim()
  return `${target} ${op} ${JSON.stringify(expected)}`
}

/** 汇总说法：空数据必须说"没有声明任何期望"，不能说"过"。 */
export function summarizeRollup(rollup?: VerdictRollup | null): { label: string; detail: string } {
  if (!rollup || rollup.total === 0) {
    return { label: OUTCOME_LABEL.undecidable, detail: '没有声明任何期望' }
  }
  return {
    label: outcomeLabel(rollup.outcome),
    detail: `${rollup.total} 条期望：${rollup.pass} 过 · ${rollup.fail} 不过 · ${rollup.undecidable} 判不了`,
  }
}

/** ISO 时间（UTC）→ 本地可读；解析不了就原样返回。 */
export function formatVerdictAt(at?: string | null): string {
  if (!at) return '—'
  const time = new Date(at)
  if (Number.isNaN(time.getTime())) return at
  return time.toLocaleString('zh-CN', { hour12: false })
}
