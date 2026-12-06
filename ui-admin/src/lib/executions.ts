import type { RunRow, TestRun } from './jagent'

/**
 * 统一执行记录：对话执行与检查项执行合成一张表。
 *
 * 用户只问"我跑过什么"，不问"这是哪种 run"。两种记录来源不同、判定语义不同，
 * 但列表层面共用一行：多一列"怎么跑的"，详情各自跳转。
 */
export type ExecutionKind = 'chat' | 'check'

export interface ExecutionRow {
  id: string
  kind: ExecutionKind
  kindLabel: string
  title: string
  status: string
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

export function executionStatusLabel(kind: ExecutionKind, status?: string | null): string {
  const value = status ?? ''
  const table = kind === 'chat' ? CHAT_STATUS : CHECK_STATUS
  return table[value] ?? value ?? '—'
}

export function mergeExecutions(runs: RunRow[], tests: TestRun[]): ExecutionRow[] {
  const rows: ExecutionRow[] = [
    ...runs.map((run) => ({
      id: run.run_id,
      kind: 'chat' as const,
      kindLabel: '对话',
      title: run.summary || run.run_id,
      status: run.status,
      at: run.at ?? '',
      href: `/runs/${run.run_id}`,
    })),
    ...tests.map((run) => ({
      id: run.test_run_id,
      kind: 'check' as const,
      kindLabel: '检查项',
      title: run.plan_id || run.test_run_id,
      status: run.status,
      at: run.finished_at || run.started_at || '',
      href: '/test-runs',
    })),
  ]
  return rows.sort((a, b) => {
    if (a.at === b.at) return 0
    return a.at < b.at ? 1 : -1
  })
}
