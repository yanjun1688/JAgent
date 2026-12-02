import { useCallback, useEffect, useState } from 'react'
import { Trash, Warning } from '@phosphor-icons/react'
import { api, ApiError, type StandardRow, type StandardUpsert } from '../lib/api'
import { cx } from '../lib/cx'

/**
 * 标准库页（M8 前台 · 消费 M5 的 /api/standards）。
 *
 * 词汇纪律（模块规格 M5 §3）：标准命中是**评估事实**——页面不用
 * "已验证/verified"措辞；标准是期望，与某次通过与否无关（PRD 铁律 5）。
 */

const PREDICATES = ['field_eq', 'status_eq', 'observation_present'] as const

interface FormState {
  standard_id: string
  env_id: string
  scene: string
  business: string
  predicate: string
  step_id: string
  field: string
  expected_text: string
  source_run_id: string
  path: string
  note: string
}

const EMPTY_FORM: FormState = {
  standard_id: '',
  env_id: '',
  scene: '',
  business: '',
  predicate: 'field_eq',
  step_id: '',
  field: 'body_json.',
  expected_text: '',
  source_run_id: '',
  path: '',
  note: '',
}

function describeError(error: unknown): string {
  if (error instanceof ApiError) return error.detail
  return '出了点问题，请再试一次。'
}

function parseExpected(text: string): { value: unknown } | { error: string } {
  const trimmed = text.trim()
  if (!trimmed) return { error: '期望值不能为空。' }
  try {
    return { value: JSON.parse(trimmed) }
  } catch {
    return { value: trimmed } // 非 JSON 字面量按字符串处理（期望 "PAID" 可直接写 PAID）
  }
}

export function StandardsLibrary() {
  const [rows, setRows] = useState<StandardRow[]>([])
  const [form, setForm] = useState<FormState>(EMPTY_FORM)
  const [editing, setEditing] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [notice, setNotice] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const [formOpen, setFormOpen] = useState(false)

  const reload = useCallback(async () => {
    try {
      setRows((await api.listStandards()).standards)
    } catch (cause) {
      setError(describeError(cause))
    }
  }, [])

  useEffect(() => {
    void reload()
  }, [reload])

  const startEdit = (row: StandardRow) => {
    setEditing(row.standard_id)
    setFormOpen(true)
    setForm({
      standard_id: row.standard_id,
      env_id: row.env_id,
      scene: row.scene,
      business: row.business,
      predicate: row.assertion.predicate,
      step_id: row.assertion.step_id,
      field: row.assertion.field,
      expected_text: JSON.stringify(row.assertion.expected ?? ''),
      source_run_id: row.source_run_id,
      path: row.path,
      note: row.note,
    })
    setError(null)
    setNotice(null)
  }

  const submit = async () => {
    const expected = parseExpected(form.expected_text)
    if ('error' in expected) {
      setError(expected.error)
      return
    }
    const payload: StandardUpsert = {
      standard_id: form.standard_id.trim(),
      env_id: form.env_id.trim(),
      scene: form.scene.trim(),
      business: form.business.trim(),
      assertion: {
        predicate: form.predicate,
        step_id: form.step_id.trim(),
        field: form.field.trim(),
        expected: expected.value,
      },
      source_run_id: form.source_run_id.trim(),
      path: form.path.trim(),
      note: form.note.trim(),
    }
    setBusy(true)
    setError(null)
    try {
      if (editing) await api.updateStandard(editing, payload)
      else await api.addStandard(payload)
      setNotice(editing ? `标准 ${editing} 已更新。` : `标准 ${payload.standard_id} 已入库；下次起草自动沿用。`)
      setForm(EMPTY_FORM)
      setEditing(null)
      setFormOpen(false)
      await reload()
    } catch (cause) {
      setError(describeError(cause))
    } finally {
      setBusy(false)
    }
  }

  const toggleDisabled = async (row: StandardRow) => {
    const nextStatus = row.status === 'active' ? 'disabled' : 'active'
    setBusy(true)
    setError(null)
    try {
      await api.updateStandard(row.standard_id, {
        standard_id: row.standard_id,
        env_id: row.env_id,
        scene: row.scene,
        business: row.business,
        assertion: row.assertion,
        source_run_id: row.source_run_id,
        note: row.note,
        path: row.path,
        status: nextStatus,
      })
      setNotice(`标准 ${row.standard_id} 已${nextStatus === 'active' ? '启用' : '停用'}。`)
      await reload()
    } catch (cause) {
      setError(describeError(cause))
    } finally {
      setBusy(false)
    }
  }

  const remove = async (standardId: string) => {
    setBusy(true)
    setError(null)
    try {
      await api.deleteStandard(standardId)
      setNotice(`标准 ${standardId} 已删除（软删：档案保留，历史可查）。`)
      if (editing === standardId) {
        setEditing(null)
        setForm(EMPTY_FORM)
      }
      await reload()
    } catch (cause) {
      setError(describeError(cause))
    } finally {
      setBusy(false)
    }
  }

  const inputClass =
    'w-full border border-night-500 bg-night-800 px-2 py-1.5 text-sm text-text-primary placeholder:text-text-tertiary focus:border-neon-cyan/60 focus:outline-none'

  return (
    <div className="mx-auto flex w-full max-w-[1400px] flex-col gap-4">
      <header className="flex flex-wrap items-baseline gap-x-3 gap-y-1">
        <h1 className="text-lg font-semibold text-text-primary">标准库</h1>
        <span className="text-sm text-text-secondary">
          标准 = 你确认过的判定标准（期望）；下次起草自动沿用。命中是评估结果，不是"已验证"。
        </span>
        <button
          type="button"
          onClick={() => {
            setEditing(null)
            setForm(EMPTY_FORM)
            setFormOpen((open) => !open)
          }}
          className="ml-auto border border-night-500 px-3 py-1.5 text-sm text-text-secondary transition-colors duration-300 ease-base hover:border-neon-cyan hover:text-text-primary"
        >
          {formOpen ? '收起表单' : '手工添加标准'}
        </button>
      </header>

      {error ? (
        <p className="flex items-center gap-2 border border-led-bad/50 bg-led-bad/10 px-3 py-2 text-sm text-led-bad">
          <Warning size={14} aria-hidden /> {error}
        </p>
      ) : null}
      {notice ? (
        <p className="border border-led-ok/40 bg-led-ok/10 px-3 py-2 text-sm text-led-ok">{notice}</p>
      ) : null}

      {formOpen ? (
        <section className="border border-night-500 bg-night-800">
          <h2 className="border-b border-night-600 px-3 py-2 text-xs text-text-secondary">
            {editing ? `编辑标准 · ${editing}` : '手工添加标准'}
          </h2>
        <div className="grid gap-3 px-3 py-3 sm:grid-cols-2">
          <label className="flex flex-col gap-1 text-xs text-text-secondary">
            标准 ID（小写字母/数字/下划线/连字符）
            <input
              value={form.standard_id}
              onChange={(event) => setForm({ ...form, standard_id: event.target.value })}
              disabled={Boolean(editing)}
              placeholder="order_paid"
              className={cx(inputClass, editing && 'opacity-60')}
            />
          </label>
          <label className="flex flex-col gap-1 text-xs text-text-secondary">
            环境归属（env_id）
            <input
              value={form.env_id}
              onChange={(event) => setForm({ ...form, env_id: event.target.value })}
              placeholder="demo_env"
              className={inputClass}
            />
          </label>
          <label className="flex flex-col gap-1 text-xs text-text-secondary">
            场景名
            <input
              value={form.scene}
              onChange={(event) => setForm({ ...form, scene: event.target.value })}
              placeholder="下单主链路"
              className={inputClass}
            />
          </label>
          <label className="flex flex-col gap-1 text-xs text-text-secondary">
            业务表达（给人看、可编辑）
            <input
              value={form.business}
              onChange={(event) => setForm({ ...form, business: event.target.value })}
              placeholder="订单终态 = 已支付"
              className={inputClass}
            />
          </label>
          <label className="flex flex-col gap-1 text-xs text-text-secondary">
            断言谓词
            <select
              value={form.predicate}
              onChange={(event) => setForm({ ...form, predicate: event.target.value })}
              className={inputClass}
            >
              {PREDICATES.map((predicate) => (
                <option key={predicate} value={predicate}>
                  {predicate}
                </option>
              ))}
            </select>
          </label>
          <label className="flex flex-col gap-1 text-xs text-text-secondary">
            步 ID（来源 run 里的步）
            <input
              value={form.step_id}
              onChange={(event) => setForm({ ...form, step_id: event.target.value })}
              placeholder="confirm"
              className={inputClass}
            />
          </label>
          <label className="flex flex-col gap-1 text-xs text-text-secondary">
            字段/观测名（field_eq 用 body_json.路径；observation_present 用观测名）
            <input
              value={form.field}
              onChange={(event) => setForm({ ...form, field: event.target.value })}
              placeholder="body_json.status"
              className={cx(inputClass, 'font-mono text-xs')}
            />
          </label>
          <label className="flex flex-col gap-1 text-xs text-text-secondary">
            期望值（JSON 字面量，字符串可直接写）
            <input
              value={form.expected_text}
              onChange={(event) => setForm({ ...form, expected_text: event.target.value })}
              placeholder="PAID 或 201"
              className={cx(inputClass, 'font-mono text-xs')}
            />
          </label>
          <label className="flex flex-col gap-1 text-xs text-text-secondary">
            来源 run（PRD S6：全部有来源记录）
            <input
              value={form.source_run_id}
              onChange={(event) => setForm({ ...form, source_run_id: event.target.value })}
              placeholder="run_xxxx"
              className={cx(inputClass, 'font-mono text-xs')}
            />
          </label>
          <label className="flex flex-col gap-1 text-xs text-text-secondary">
            关联路径（可选，如 /users）：知识档案章节按它自动引用本标准
            <input
              value={form.path}
              onChange={(event) => setForm({ ...form, path: event.target.value })}
              placeholder="/users"
              className={cx(inputClass, 'font-mono text-xs')}
            />
          </label>
          <label className="flex flex-col gap-1 text-xs text-text-secondary">
            备注
            <input
              value={form.note}
              onChange={(event) => setForm({ ...form, note: event.target.value })}
              className={inputClass}
            />
          </label>
        </div>
        <div className="flex gap-2 border-t border-night-600 px-3 py-2">
          <button
            type="button"
            onClick={() => void submit()}
            disabled={busy}
            className="border border-neon-cyan/60 px-3 py-1 text-xs text-neon-cyan hover:bg-neon-cyan/10 disabled:opacity-60"
          >
            {editing ? '保存修改' : '入库'}
          </button>
          {editing ? (
            <button
              type="button"
              onClick={() => {
                setEditing(null)
                setForm(EMPTY_FORM)
              }}
              className="border border-night-500 px-3 py-1 text-xs text-text-secondary hover:text-text-primary"
            >
              取消编辑
            </button>
          ) : null}
        </div>
        </section>
      ) : null}

      <section className="border border-night-500 bg-night-800">
        <h2 className="border-b border-night-600 px-3 py-2 text-xs text-text-secondary">
          标准清单（{rows.length}）
        </h2>
        {rows.length === 0 ? (
          <p className="px-3 py-6 text-center text-sm text-text-tertiary">
            还没有标准。确认卡入库（勾选"保存为标准"）或在这里手工添加。
          </p>
        ) : (
          <ul>
            {rows.map((row) => (
              <li key={row.standard_id} className="border-b border-night-600 px-3 py-2 last:border-0">
                <div className="flex flex-wrap items-center gap-2">
                  <span
                    className={cx(
                      'font-mono text-xs',
                      row.status === 'invalid' ? 'text-led-bad' : 'text-text-primary',
                    )}
                  >
                    {row.standard_id}
                  </span>
                  <span className="text-xs text-text-secondary">{row.scene}</span>
                  <span className="text-xs text-text-secondary">{row.business}</span>
                  <span className="font-mono text-xs text-text-tertiary">
                    {row.assertion?.predicate} @ {row.assertion?.step_id}
                  </span>
                  {row.status === 'disabled' ? (
                    <span className="border border-night-500 px-1.5 py-0.5 font-mono text-xs text-text-tertiary">
                      已停用
                    </span>
                  ) : null}
                  {row.status === 'deleted' ? (
                    <span className="border border-night-500 px-1.5 py-0.5 font-mono text-xs text-text-tertiary">
                      已删除
                    </span>
                  ) : null}
                  {row.status === 'invalid' ? (
                    <span className="flex items-center gap-1 border border-led-bad/50 px-1.5 py-0.5 font-mono text-xs text-led-bad">
                      <Warning size={10} aria-hidden /> {row.reason}
                    </span>
                  ) : null}
                  <span className="ml-auto flex gap-1.5">
                    {row.status === 'active' || row.status === 'disabled' ? (
                      <button
                        type="button"
                        onClick={() => void toggleDisabled(row)}
                        disabled={busy}
                        className="border border-night-500 px-2 py-0.5 text-xs text-text-secondary hover:text-text-primary disabled:opacity-60"
                        title="停用 = 退出评估与沿用；历史保留"
                      >
                        {row.status === 'active' ? '停用' : '启用'}
                      </button>
                    ) : null}
                    {row.status !== 'invalid' ? (
                      <button
                        type="button"
                        onClick={() => startEdit(row)}
                        className="border border-night-500 px-2 py-0.5 text-xs text-text-secondary hover:text-text-primary"
                      >
                        编辑
                      </button>
                    ) : null}
                    {row.status !== 'deleted' ? (
                      <button
                        type="button"
                        onClick={() => void remove(row.standard_id)}
                        disabled={busy}
                        className="flex items-center gap-1 border border-led-bad/40 px-2 py-0.5 text-xs text-led-bad hover:bg-led-bad/10 disabled:opacity-60"
                        title="软删：档案保留，历史可查"
                      >
                        <Trash size={11} aria-hidden />
                        删除
                      </button>
                    ) : null}
                  </span>
                </div>
                <p className="mt-1 font-mono text-xs text-text-tertiary">来源：{row.source_run_id}</p>
              </li>
            ))}
          </ul>
        )}
      </section>
    </div>
  )
}
