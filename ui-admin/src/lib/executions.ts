import type { RunRow, TestRun } from './jagent'

/**
 * 统一执行记录：对话执行与检查项执行合成一张表。
 *
 * 两列刻意分开：
 * - `execution` 是"跑完了没有"（completed / failed / …）；
 * - `verdict` 是"过没过"（passed / failed，或空 = 没有测试结论）。
 * 执行完成不等于通过——这是这个产品最容易混的一条。
 */
export type ExecutionKind = 'chat' | 'check'

export interface ExecutionRow {
  id: string
  kind: ExecutionKind
  kindLabel: string
  title: string
  status: string
  /** 执行状态（跑完了没有）。 */
  execution: string
  /** 测试结论（过没过）；空字符串 = 这次执行没有测试结论。 */
  verdict: string
  at: string
  href: string
}

const CHAT_STATUS: Record<string, string> = {
  completed: '完成',
  failed: '失败',
  running: '进行中',
  waiting_human: '待确认',
  cancelled: '已取消',
  planning: '准备中',
}

const CHECK_STATUS: Record<string, string> = {
  passed: '通过',
  failed: '未通过',
}

const CHAT_VERDICT: Record<string, string> = {
  passed: '通过',
  failed: '未通过',
}

export function executionStatusLabel(kind: ExecutionKind, status?: string | null): string {
  const value = status ?? ''
  const table = kind === 'chat' ? CHAT_STATUS : CHECK_STATUS
  return table[value] ?? value ?? '—'
}

export function verdictLabel(verdict?: string | null): string {
  if (!verdict) return '—'
  return CHAT_VERDICT[verdict] ?? verdict
}

export function mergeExecutions(runs: RunRow[], tests: TestRun[]): ExecutionRow[] {
  const rows: ExecutionRow[] = [
    ...runs.map((run) => ({
      id: run.run_id,
      kind: 'chat' as const,
      kindLabel: '对话',
      title: run.summary || run.run_id,
      status: run.status,
      execution: executionStatusLabel('chat', run.status),
      // 没有工具报告时为空：不能把"跑完了"当成"通过"。
      verdict: run.test_verdict ?? '',
      at: run.at ?? '',
      href: `/runs/${run.run_id}`,
    })),
    ...tests.map((run) => ({
      id: run.test_run_id,
      kind: 'check' as const,
      kindLabel: '检查项',
      title: run.plan_id || run.test_run_id,
      status: run.status,
      execution: '跑完',
      verdict: run.status,
      at: run.finished_at || run.started_at || '',
      href: '/test-runs',
    })),
  ]
  return rows.sort((a, b) => {
    if (a.at === b.at) return 0
    return a.at < b.at ? 1 : -1
  })
}
