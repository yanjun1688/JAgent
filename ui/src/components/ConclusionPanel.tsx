import { useCallback, useEffect, useMemo, useState } from 'react'
import { WarningCircle } from '@phosphor-icons/react'
import {
  api,
  type RunRow,
  type StandardsDiff,
  type StandardRow,
  type StandardVerdict,
  type VerdictLedgerEntry,
  type VerdictLedgerRecord,
} from '../lib/api'
import { cx } from '../lib/cx'

interface ConclusionPanelProps {
  /** 结论页只呈现当前 run；run 切换时重新投影，不缓存判定。 */
  runId: string | null
  /** 运行中禁用重跑：零新端点方案下重跑 = 发一条预填话术走 /chat。 */
  live: boolean
  onRerun: (text: string) => void
}

const RERUN_TEXT = '按刚才的场景再跑一遍，沿用已确认的标准逐条核对（只列差异，不判断原因）'

const VERDICT_LABEL: Record<string, string> = {
  hit: '命中',
  miss: '未命中',
  undecidable: '判不了',
}

function verdictTone(verdict: string): string {
  if (verdict === 'hit') return 'text-led-ok'
  if (verdict === 'miss') return 'text-led-bad'
  return 'text-led-warn'
}

function decisionsFor(ledger: VerdictLedgerRecord[], runId: string): Map<string, VerdictLedgerEntry> {
  const found = new Map<string, VerdictLedgerEntry>()
  for (const record of ledger) {
    if (record.run_id !== runId) continue
    for (const entry of record.entries ?? []) {
      if (entry && typeof entry.standard_id === 'string') found.set(entry.standard_id, entry)
    }
  }
  return found
}

/** PRD S5 结论页：一页结论 + 判定依据（评估事实）+ 待用户签发逐条处理。 */
export function ConclusionPanel({ runId, live, onRerun }: ConclusionPanelProps) {
  const [onePager, setOnePager] = useState('')
  const [verdicts, setVerdicts] = useState<StandardVerdict[]>([])
  const [ledger, setLedger] = useState<VerdictLedgerRecord[]>([])
  const [runs, setRuns] = useState<RunRow[]>([])
  const [standards, setStandards] = useState<StandardRow[]>([])
  const [previousRunId, setPreviousRunId] = useState('')
  const [diff, setDiff] = useState<StandardsDiff | null>(null)
  const [diffError, setDiffError] = useState<string | null>(null)
  const [reasons, setReasons] = useState<Record<string, string>>({})
  const [busyId, setBusyId] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)

  const load = useCallback(async () => {
    if (!runId) {
      setOnePager('')
      setVerdicts([])
      setLedger([])
      setRuns([])
      return
    }
    try {
      const [exported, evaluation, history, runPage, standardPage] = await Promise.all([
        api.runExport(runId),
        api.evaluateRunStandards(runId),
        api.listVerdicts(),
        api.listRuns(),
        api.listStandards(),
      ])
      setOnePager(exported.one_pager)
      setVerdicts(evaluation.verdicts)
      setLedger(history.verdicts)
      setStandards(standardPage.standards)
      const terminal = runPage.runs.filter(
        (item) => item.run_id !== runId && ['completed', 'failed', 'cancelled'].includes(item.status),
      )
      setRuns(terminal)
      setPreviousRunId((current) =>
        terminal.some((item) => item.run_id === current) ? current : (terminal[0]?.run_id ?? ''),
      )
      setError(null)
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err))
    }
  }, [runId])

  useEffect(() => {
    void load()
  }, [load])

  const decided = useMemo(() => (runId ? decisionsFor(ledger, runId) : new Map()), [ledger, runId])
  const undecidable = verdicts.filter((item) => item.verdict === 'undecidable' && !decided.has(item.standard_id))

  const compare = async () => {
    if (!runId || !previousRunId) return
    try {
      setDiff(await api.compareStandards(runId, previousRunId))
      setDiffError(null)
    } catch (err) {
      setDiff(null)
      setDiffError(err instanceof Error ? err.message : String(err))
    }
  }

  const businessOf = (standardId: string) =>
    standards.find((item) => item.standard_id === standardId)?.business || standardId

  const sign = async (standardId: string, decision: 'signed' | 'rejected') => {
    if (!runId) return
    setBusyId(standardId)
    try {
      await api.signVerdicts(runId, [
        { standard_id: standardId, decision, reason: (reasons[standardId] ?? '').trim() },
      ])
      await load()
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err))
    } finally {
      setBusyId(null)
    }
  }

  return (
    <div className="min-h-0 flex-1 overflow-y-auto scroll-thin px-4 py-4 sm:px-6">
      <div className="mx-auto flex w-full max-w-[1000px] flex-col gap-4">
        <header className="flex flex-wrap items-center gap-2">
          <h2 className="font-display text-sm font-medium uppercase tracking-[0.14em] text-text-primary neon-cyan-glow">
            结论页
          </h2>
          <span className="font-mono text-[10px] uppercase tracking-[0.16em] text-text-tertiary">
            {runId ?? '未选择任务'}
          </span>
          <span className="ml-auto font-mono text-[10px] text-text-tertiary">
            待用户签发（{undecidable.length}）
          </span>
          <button
            type="button"
            disabled={!runId || live}
            onClick={() => onRerun(RERUN_TEXT)}
            title="按同一场景再发一条消息；命中标准则免追问，写操作仍走确认"
            className="border border-neon-cyan/50 px-2 py-1 font-mono text-[10px] text-neon-cyan transition-colors duration-300 ease-base hover:bg-neon-cyan/10 disabled:cursor-not-allowed disabled:opacity-60"
          >
            再跑一遍
          </button>
        </header>

        {error ? (
          <p className="flex items-start gap-2 border border-led-bad/50 bg-led-bad/5 px-3 py-2 text-xs text-led-bad">
            <WarningCircle size={14} className="mt-0.5 shrink-0" aria-hidden />
            {error}
          </p>
        ) : null}

        {!runId ? (
          <p className="text-xs text-text-tertiary">发一句话完成一次任务后，这里会显示结论与判定依据。</p>
        ) : null}

        <section>
          <h3 className="mb-1 font-mono text-[10px] uppercase tracking-[0.16em] text-text-tertiary">
            一页结论（代码投影 · 已脱敏）
          </h3>
          <pre
            className={cx(
              'max-h-52 overflow-auto whitespace-pre-wrap break-words border border-night-600 bg-night-900 px-3 py-2',
              'font-mono text-xs leading-relaxed text-text-primary scroll-thin [overflow-wrap:anywhere]',
            )}
          >
            {onePager || (runId ? '正在读取…' : '完成一次任务后，这里会显示代码生成的一页结论。')}
          </pre>
        </section>

        <section>
          <h3 className="mb-1 font-mono text-[10px] uppercase tracking-[0.16em] text-text-tertiary">
            判定依据（评估事实，非验证事实）
          </h3>
          {verdicts.length === 0 ? (
            <p className="text-xs text-text-tertiary">本次没有 active 标准参与求值。</p>
          ) : (
            <ul className="flex flex-col gap-2">
              {verdicts.map((item) => {
                const done = decided.get(item.standard_id)
                const isPending = item.verdict === 'undecidable' && !done
                const reason = reasons[item.standard_id] ?? ''
                return (
                  <li key={item.standard_id} className="border border-night-600 bg-night-800/40 px-3 py-2">
                    <div className="flex flex-wrap items-center gap-2">
                      <span className={cx('font-mono text-[10px]', verdictTone(item.verdict))}>
                        {VERDICT_LABEL[item.verdict] ?? item.verdict}
                      </span>
                      <span className="text-xs text-text-primary">{item.business || item.scene}</span>
                      <span className="ml-auto font-mono text-[10px] text-text-tertiary">
                        {item.standard_id}
                      </span>
                    </div>
                    <p className="mt-1 text-[11px] leading-relaxed text-text-secondary">{item.detail}</p>
                    {done ? (
                      <p className="mt-1 font-mono text-[10px] text-text-tertiary">
                        {done.decision === 'signed' ? '已签发' : '已驳回'} · {done.reason || '无原因'}
                      </p>
                    ) : null}
                    {isPending ? (
                      <div className="mt-2 flex flex-wrap gap-2">
                        <label className="sr-only" htmlFor={`verdict-reason-${item.standard_id}`}>
                          签发或驳回原因
                        </label>
                        <input
                          id={`verdict-reason-${item.standard_id}`}
                          value={reason}
                          onChange={(event) =>
                            setReasons((current) => ({ ...current, [item.standard_id]: event.target.value }))
                          }
                          placeholder="原因（驳回时必填，会记进签发账本）"
                          className={cx(
                            'min-w-[180px] flex-1 border border-night-500 bg-night-900 px-2 py-1.5 text-xs text-text-primary',
                            'placeholder:text-text-tertiary focus:border-neon-cyan focus:outline-none',
                          )}
                        />
                        <button
                          type="button"
                          disabled={busyId === item.standard_id}
                          onClick={() => void sign(item.standard_id, 'signed')}
                          className="border border-led-ok/70 px-3 py-1.5 text-xs text-led-ok transition-colors duration-300 ease-base hover:bg-led-ok/10 disabled:cursor-not-allowed disabled:opacity-60"
                        >
                          签发
                        </button>
                        <button
                          type="button"
                          disabled={busyId === item.standard_id || !reason.trim()}
                          onClick={() => void sign(item.standard_id, 'rejected')}
                          className="border border-led-bad/60 px-3 py-1.5 text-xs text-led-bad transition-colors duration-300 ease-base hover:bg-led-bad/10 disabled:cursor-not-allowed disabled:opacity-60"
                        >
                          驳回并写原因
                        </button>
                      </div>
                    ) : null}
                  </li>
                )
              })}
            </ul>
          )}
        </section>

        <section>
          <h3 className="mb-1 font-mono text-[10px] uppercase tracking-[0.16em] text-text-tertiary">
            重跑差异（F7 简版 · 只列差异不判原因）
          </h3>
          <div className="flex flex-wrap items-center gap-2">
            <label className="sr-only" htmlFor="previous-run">
              与哪次任务对照
            </label>
            <select
              id="previous-run"
              value={previousRunId}
              onChange={(event) => {
                setPreviousRunId(event.target.value)
                setDiff(null)
              }}
              className="min-w-[200px] border border-night-500 bg-night-900 px-2 py-1.5 font-mono text-[11px] text-text-primary focus:border-neon-cyan focus:outline-none"
            >
              {runs.length === 0 ? (
                <option value="">没有可对照的已结束任务</option>
              ) : (
                runs.map((item) => (
                  <option key={item.run_id} value={item.run_id}>
                    {item.run_id} · {item.status}
                  </option>
                ))
              )}
            </select>
            <button
              type="button"
              disabled={!runId || !previousRunId}
              onClick={() => void compare()}
              className="border border-neon-cyan/50 px-3 py-1.5 text-xs text-neon-cyan transition-colors duration-300 ease-base hover:bg-neon-cyan/10 disabled:cursor-not-allowed disabled:opacity-60"
            >
              看差异
            </button>
            <span className="font-mono text-[10px] text-text-tertiary">
              上次判不了/未命中的标准不在差异中
            </span>
          </div>
          {diffError ? <p className="mt-2 text-xs text-led-bad">{diffError}</p> : null}
          {diff ? (
            <div className="mt-2 grid gap-2 sm:grid-cols-3">
              {(
                [
                  ['通过', diff.passed, 'text-led-ok'],
                  ['新失败', diff.new_failures, 'text-led-bad'],
                  ['标准失效', diff.invalidated, 'text-led-warn'],
                ] as const
              ).map(([label, ids, tone]) => (
                <div key={label} className="border border-night-600 bg-night-800/40 px-3 py-2">
                  <p className={cx('font-mono text-[10px] uppercase tracking-[0.16em]', tone)}>{label}</p>
                  {ids.length === 0 ? (
                    <p className="mt-1 text-[11px] text-text-tertiary">无</p>
                  ) : (
                    <ul className="mt-1 flex flex-col gap-1">
                      {ids.map((id) => (
                        <li key={id} className="text-[11px] text-text-secondary">
                          {businessOf(id)} <span className="font-mono text-[10px] text-text-tertiary">({id})</span>
                        </li>
                      ))}
                    </ul>
                  )}
                </div>
              ))}
            </div>
          ) : null}
        </section>
      </div>
    </div>
  )
}
