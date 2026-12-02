import { useCallback, useEffect, useState } from 'react'
import { CheckCircle, Trash, Warning } from '@phosphor-icons/react'
import { api, ApiError, type EnvironmentRow, type EnvironmentUpsert } from '../lib/api'
import { cx } from '../lib/cx'

/**
 * 被测环境管理页（M8 前台 · 消费 M1 的 /api/environments）。
 *
 * 边界事实：API 返回的是脱敏视图（auth.value 恒 `***`）——编辑时凭据不回显，
 * 改鉴权必须重填（服务端不提供"保持原值"魔法值，诚实优于方便）。
 * 激活即切换"当前被测目标"，下一次执行生效（I7 无热切换）。
 */

const AUTH_TYPES = ['none', 'bearer', 'basic', 'cookie'] as const

interface FormState {
  env_id: string
  name: string
  base_url: string
  auth_type: string
  auth_value: string
  headers_text: string
  tls_allow_self_signed: boolean
  note: string
}

const EMPTY_FORM: FormState = {
  env_id: '',
  name: '',
  base_url: 'https://',
  auth_type: 'none',
  auth_value: '',
  headers_text: '',
  tls_allow_self_signed: false,
  note: '',
}

function describeError(error: unknown): string {
  if (error instanceof ApiError) return error.detail
  return '出了点问题，请再试一次。'
}

function parseHeaders(text: string): Record<string, string> | null {
  const trimmed = text.trim()
  if (!trimmed) return {}
  const out: Record<string, string> = {}
  for (const line of trimmed.split('\n')) {
    const index = line.indexOf(':')
    if (index <= 0) return null
    out[line.slice(0, index).trim()] = line.slice(index + 1).trim()
  }
  return out
}

export function EnvironmentManager({ onChanged }: { onChanged?: () => void }) {
  const [rows, setRows] = useState<EnvironmentRow[]>([])
  const [active, setActive] = useState<string | null>(null)
  const [form, setForm] = useState<FormState>(EMPTY_FORM)
  const [editing, setEditing] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [notice, setNotice] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const [formOpen, setFormOpen] = useState(false)

  const reload = useCallback(async () => {
    try {
      const page = await api.listEnvironments()
      setRows(page.environments)
      setActive(page.active)
    } catch (cause) {
      setError(describeError(cause))
    }
  }, [])

  useEffect(() => {
    void reload()
  }, [reload])

  const startEdit = (row: EnvironmentRow) => {
    setEditing(row.env_id)
    setFormOpen(true)
    setForm({
      env_id: row.env_id,
      name: row.name,
      base_url: row.base_url,
      auth_type: row.auth.type,
      auth_value: '',
      headers_text: Object.entries(row.headers)
        .map(([key, value]) => `${key}: ${value}`)
        .join('\n'),
      tls_allow_self_signed: row.tls_allow_self_signed,
      note: row.note,
    })
    setError(null)
    setNotice(null)
  }

  const submit = async () => {
    const headers = parseHeaders(form.headers_text)
    if (headers === null) {
      setError('请求头格式：每行一个 `名字: 值`。')
      return
    }
    const payload: EnvironmentUpsert = {
      env_id: form.env_id.trim(),
      name: form.name.trim(),
      base_url: form.base_url.trim(),
      auth: { type: form.auth_type, value: form.auth_value },
      headers,
      tls_allow_self_signed: form.tls_allow_self_signed,
      note: form.note.trim(),
    }
    setBusy(true)
    setError(null)
    try {
      if (editing) await api.updateEnvironment(editing, payload)
      else await api.addEnvironment(payload)
      setNotice(editing ? `环境 ${editing} 已更新。` : `环境 ${payload.env_id} 已创建；记得激活。`)
      setForm(EMPTY_FORM)
      setEditing(null)
      setFormOpen(false)
      await reload()
      onChanged?.()
    } catch (cause) {
      setError(describeError(cause))
    } finally {
      setBusy(false)
    }
  }

  const remove = async (envId: string) => {
    setBusy(true)
    setError(null)
    try {
      await api.deleteEnvironment(envId)
      setNotice(`环境 ${envId} 已删除（软删：档案保留，历史可查）。`)
      if (editing === envId) {
        setEditing(null)
        setForm(EMPTY_FORM)
      }
      await reload()
      onChanged?.()
    } catch (cause) {
      setError(describeError(cause))
    } finally {
      setBusy(false)
    }
  }

  const switchTo = async (envId: string | null) => {
    setBusy(true)
    setError(null)
    try {
      if (envId === null) await api.deactivateEnvironment()
      else await api.activateEnvironment(envId)
      setNotice(envId ? `当前被测目标已切到 ${envId}；下一次执行即生效。` : '已取消绑定；http 调用会如实报未绑定。')
      await reload()
      onChanged?.()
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
        <h1 className="text-lg font-semibold text-text-primary">被测环境</h1>
        <span className="text-sm text-text-secondary">
          "环境" = 被测目标的指向；切换环境 = 切换被测目标。凭据只在服务端档案里，页面永远看不到。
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
          {formOpen ? '收起表单' : '新建环境'}
        </button>
      </header>

      {error ? (
        <p className="flex items-center gap-2 border border-led-bad/50 bg-led-bad/10 px-3 py-2 text-sm text-led-bad">
          <Warning size={14} aria-hidden /> {error}
        </p>
      ) : null}
      {notice ? (
        <p className="flex items-center gap-2 border border-led-ok/40 bg-led-ok/10 px-3 py-2 text-sm text-led-ok">
          <CheckCircle size={14} aria-hidden /> {notice}
        </p>
      ) : null}

      {formOpen ? (
        <section className="border border-night-500 bg-night-800">
          <h2 className="border-b border-night-600 px-3 py-2 text-xs text-text-secondary">
            {editing ? `编辑环境 · ${editing}` : '新建环境'}
          </h2>
        <div className="grid gap-3 px-3 py-3 sm:grid-cols-2">
          <label className="flex flex-col gap-1 text-xs text-text-secondary">
            环境名 ID（小写字母/数字/下划线/连字符）
            <input
              value={form.env_id}
              onChange={(event) => setForm({ ...form, env_id: event.target.value })}
              disabled={Boolean(editing)}
              placeholder="demo_env"
              className={cx(inputClass, editing && 'opacity-60')}
            />
          </label>
          <label className="flex flex-col gap-1 text-xs text-text-secondary">
            显示名
            <input
              value={form.name}
              onChange={(event) => setForm({ ...form, name: event.target.value })}
              placeholder="测试环境"
              className={inputClass}
            />
          </label>
          <label className="flex flex-col gap-1 text-xs text-text-secondary sm:col-span-2">
            base_url（完整 http(s) 地址）
            <input
              value={form.base_url}
              onChange={(event) => setForm({ ...form, base_url: event.target.value })}
              placeholder="https://api.example.com"
              className={inputClass}
            />
          </label>
          <label className="flex flex-col gap-1 text-xs text-text-secondary">
            鉴权类型
            <select
              value={form.auth_type}
              onChange={(event) => setForm({ ...form, auth_type: event.target.value })}
              className={inputClass}
            >
              {AUTH_TYPES.map((type) => (
                <option key={type} value={type}>
                  {type}
                </option>
              ))}
            </select>
          </label>
          <label className="flex flex-col gap-1 text-xs text-text-secondary">
            凭据值
            {editing ? '（编辑时需重填；服务端不回显）' : '（bearer=token；basic=base64(user:pass)；cookie=Cookie 头值）'}
            <input
              type="password"
              value={form.auth_value}
              onChange={(event) => setForm({ ...form, auth_value: event.target.value })}
              disabled={form.auth_type === 'none'}
              placeholder={form.auth_type === 'none' ? '无需凭据' : editing ? '重填凭据' : '凭据'}
              className={cx(inputClass, form.auth_type === 'none' && 'opacity-60')}
            />
          </label>
          <label className="flex flex-col gap-1 text-xs text-text-secondary sm:col-span-2">
            业务请求头模板（每行 `名字: 值`；凭据由鉴权类型注入，同名会被覆盖）
            <textarea
              value={form.headers_text}
              onChange={(event) => setForm({ ...form, headers_text: event.target.value })}
              rows={2}
              placeholder={'X-Channel: qa'}
              className={cx(inputClass, 'font-mono text-xs')}
            />
          </label>
          <label className="flex items-center gap-2 text-xs text-text-secondary">
            <input
              type="checkbox"
              checked={form.tls_allow_self_signed}
              onChange={(event) => setForm({ ...form, tls_allow_self_signed: event.target.checked })}
            />
            允许自签名证书（只影响这个环境的连接）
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
            className="border border-neon-cyan/60 px-3 py-1 text-xs text-neon-cyan transition-colors duration-300 ease-base hover:bg-neon-cyan/10 disabled:opacity-60"
          >
            {editing ? '保存修改' : '创建环境'}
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
          环境清单（{rows.length}）
        </h2>
        {rows.length === 0 ? (
          <p className="px-3 py-6 text-center text-sm text-text-tertiary">
            还没有环境。建一个，激活，然后回工作台说第一句话。
          </p>
        ) : (
          <ul>
            {rows.map((row) => (
              <li key={row.env_id} className="border-b border-night-600 px-3 py-2 last:border-0">
                <div className="flex flex-wrap items-center gap-2">
                  <span
                    className={cx(
                      'font-mono text-xs',
                      row.status === 'invalid' ? 'text-led-bad' : 'text-text-primary',
                    )}
                  >
                    {row.env_id}
                  </span>
                  <span className="text-xs text-text-secondary">{row.name}</span>
                  <span className="font-mono text-xs text-text-tertiary">{row.base_url}</span>
                  <span className="font-mono text-xs text-text-tertiary">auth: {row.auth?.type ?? '?'}</span>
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
                  {active === row.env_id ? (
                    <span className="border border-led-ok/40 px-1.5 py-0.5 font-mono text-xs text-led-ok">
                      当前被测目标
                    </span>
                  ) : null}
                  <span className="ml-auto flex gap-1.5">
                    {row.status === 'ok' && active !== row.env_id ? (
                      <button
                        type="button"
                        onClick={() => void switchTo(row.env_id)}
                        disabled={busy}
                        className="border border-led-ok/40 px-2 py-0.5 text-xs text-led-ok hover:bg-led-ok/10 disabled:opacity-60"
                      >
                        激活
                      </button>
                    ) : null}
                    {active === row.env_id ? (
                      <button
                        type="button"
                        onClick={() => void switchTo(null)}
                        disabled={busy}
                        className="border border-night-500 px-2 py-0.5 text-xs text-text-secondary hover:text-text-primary disabled:opacity-60"
                      >
                        取消绑定
                      </button>
                    ) : null}
                    {row.status === 'ok' ? (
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
                        onClick={() => void remove(row.env_id)}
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
                {row.note ? <p className="mt-1 text-xs text-text-tertiary">{row.note}</p> : null}
              </li>
            ))}
          </ul>
        )}
      </section>
    </div>
  )
}
