import { useCallback, useEffect, useMemo, useState } from 'react'
import { Trash, Warning } from '@phosphor-icons/react'
import {
  api,
  ApiError,
  type EnvironmentRow,
  type StandardRow,
  type StandardUpsert,
  type VerifyStep,
  type VerifyView,
} from '../lib/api'
import { cx } from '../lib/cx'

/**
 * 标准库页（M8 前台 · 消费 M5 的 /api/standards）。
 *
 * 词汇纪律（模块规格 M5 §3）：标准命中是**评估事实**——页面不用
 * "已验证/verified"措辞；标准是期望，与某次通过与否无关（PRD 铁律 5）。
 *
 * 表单分两层：
 * - 引导层（默认）：从一次运行里挑「步骤 → 核对项」，当前值直接当期望；
 * - 高级层（折叠）：原始 predicate / step / field / expected / env / 来源。
 *   老手或从外部导入时用，普通用户不必看见 field_eq、body_json.* 这些词。
 */

const PREDICATES = ['field_eq', 'status_eq', 'observation_present'] as const

const PREDICATE_LABEL: Record<string, string> = {
  field_eq: '字段等于',
  status_eq: '状态码等于',
  observation_present: '观测存在',
}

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
  field: '',
  expected_text: '',
  source_run_id: '',
  path: '',
  note: '',
}

type FieldKind = 'status' | 'field' | 'present'

interface FieldOption {
  key: string
  label: string
  kind: FieldKind
  value: string
  sample?: unknown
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
    return { value: trimmed } // 非 JSON 字面量按字符串处理（期望 PAID 可直接写 PAID）
  }
}

function slugify(value: string): string {
  const slug = value
    .toLowerCase()
    .replace(/[^a-z0-9_-]+/g, '_')
    .replace(/^_+|_+$/g, '')
    .slice(0, 48)
  return slug || 'standard'
}

function formatExpected(value: unknown): string {
  if (typeof value === 'string') return value
  if (value === undefined) return ''
  return JSON.stringify(value)
}

function sampleLabel(value: unknown): string {
  const text = typeof value === 'string' ? value : JSON.stringify(value)
  return text.length > 60 ? `${text.slice(0, 57)}…` : text
}

function flattenJson(value: unknown, prefix: string): { path: string; value: unknown }[] {
  if (value && typeof value === 'object' && !Array.isArray(value)) {
    return Object.entries(value as Record<string, unknown>).flatMap(([key, child]) =>
      flattenJson(child, `${prefix}.${key}`),
    )
  }
  return [{ path: prefix, value }]
}

/** 一步的观测 → 可挑的核对项（状态码 / 普通观测 / body JSON 叶子 / 观测存在）。 */
function fieldOptions(step: VerifyStep | undefined): FieldOption[] {
  if (!step) return []
  const observations = step.observations ?? {}
  const options: FieldOption[] = []
  if (observations.status !== undefined) {
    options.push({ key: 'status:status', label: 'HTTP 状态码', kind: 'status', value: 'status', sample: observations.status })
  }
  for (const [key, value] of Object.entries(observations)) {
    if (key === 'status' || key === 'body') continue
    options.push({ key: `field:${key}`, label: key, kind: 'field', value: key, sample: value })
  }
  const body = observations.body
  if (typeof body === 'string') {
    try {
      const parsed = JSON.parse(body)
      if (parsed && typeof parsed === 'object') {
        for (const leaf of flattenJson(parsed, 'body_json')) {
          options.push({
            key: `field:${leaf.path}`,
            label: leaf.path,
            kind: 'field',
            value: leaf.path,
            sample: leaf.value,
          })
        }
      }
    } catch {
      // body 不是 JSON：只能按 observation_present 或原始观测名核对
    }
  } else if (body && typeof body === 'object') {
    for (const leaf of flattenJson(body, 'body_json')) {
      options.push({
        key: `field:${leaf.path}`,
        label: leaf.path,
        kind: 'field',
        value: leaf.path,
        sample: leaf.value,
      })
    }
  }
  for (const key of Object.keys(observations)) {
    options.push({ key: `present:${key}`, label: `观测存在：${key}`, kind: 'present', value: key })
  }
  return options
}

function kindOf(predicate: string): FieldKind {
  if (predicate === 'status_eq') return 'status'
  if (predicate === 'observation_present') return 'present'
  return 'field'
}

function isScalar(value: unknown): boolean {
  return typeof value === 'string' || typeof value === 'number' || typeof value === 'boolean'
}

/**
 * 默认核对项：优先状态码，其次短标量，最后"观测存在"。
 * 不拿数组/长 JSON 当默认值——那会把期望输入和业务表达撑爆，用户看不懂。
 */
function defaultField(options: FieldOption[]): FieldOption | undefined {
  const status = options.find((option) => option.kind === 'status')
  if (status) return status
  const scalar = options.find(
    (option) =>
      option.kind === 'field' &&
      option.value !== 'ok' &&
      isScalar(option.sample) &&
      String(option.sample).trim().length > 0 &&
      String(option.sample).length <= 80 &&
      !String(option.sample).startsWith('{') &&
      !String(option.sample).startsWith('['),
  )
  if (scalar) return scalar
  return options.find((option) => option.kind === 'present')
}

function suggestBusiness(stepId: string, option: FieldOption, expected: string): string {
  if (option.kind === 'present') return `步骤 ${stepId} 的观测 ${option.label.replace('观测存在：', '')} 应在场`
  if (!expected) return `步骤 ${stepId} 的 ${option.label}`
  if (expected.startsWith('[') || expected.startsWith('{')) {
    return `步骤 ${stepId} 的 ${option.label} 与本次一致`
  }
  const shown = expected.length > 40 ? `${expected.slice(0, 39)}…` : expected
  return `步骤 ${stepId} 的 ${option.label} 等于 ${shown}`
}

export function StandardsLibrary({ runId, sceneHint }: { runId?: string | null; sceneHint?: string }) {
  const [rows, setRows] = useState<StandardRow[]>([])
  const [form, setForm] = useState<FormState>(EMPTY_FORM)
  const [editing, setEditing] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [notice, setNotice] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const [formOpen, setFormOpen] = useState(false)
  const [candidates, setCandidates] = useState<VerifyView | null>(null)
  const [envs, setEnvs] = useState<EnvironmentRow[]>([])
  const [advancedOpen, setAdvancedOpen] = useState(false)
  const [businessTouched, setBusinessTouched] = useState(false)
  const [idTouched, setIdTouched] = useState(false)
  const [guideError, setGuideError] = useState<string | null>(null)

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

  useEffect(() => {
    api
      .listEnvironments()
      .then((page) => {
        setEnvs(page.environments.filter((row) => row.status === 'ok'))
        setForm((current) => {
          if (current.env_id) return current
          const fallback = page.active ?? page.environments.find((row) => row.status === 'ok')?.env_id ?? ''
          return { ...current, env_id: fallback }
        })
      })
      .catch(() => setEnvs([]))
  }, [])

  // 打开表单时取当前 run 的步骤与观测，供「从运行里挑」使用。
  useEffect(() => {
    if (!formOpen || !runId) {
      setCandidates(null)
      return
    }
    let cancelled = false
    api
      .verifyRun(runId)
      .then((view) => {
        if (cancelled) return
        setCandidates(view)
        if (editing) return
        setForm((current) => {
          if (current.step_id) return current
          const first = view.steps[0]
          if (!first) return current
          const option = defaultField(fieldOptions(first))
          if (!option) return { ...current, step_id: first.step_id, source_run_id: runId }
          const expected = option.kind === 'present' ? '' : formatExpected(option.sample)
          return {
            ...current,
            step_id: first.step_id,
            source_run_id: runId,
            predicate: option.kind === 'status' ? 'status_eq' : option.kind === 'present' ? 'observation_present' : 'field_eq',
            field: option.value,
            expected_text: expected,
            business: suggestBusiness(first.step_id, option, expected),
            standard_id: slugify(`${first.step_id}_${option.value}`),
          }
        })
      })
      .catch(() => {
        if (!cancelled) setCandidates(null)
      })
    return () => {
      cancelled = true
    }
  }, [formOpen, runId, editing])

  const steps = candidates?.steps ?? []
  const selectedStep = steps.find((step) => step.step_id === form.step_id)
  const options = useMemo(() => fieldOptions(selectedStep), [selectedStep])
  const kind = kindOf(form.predicate)
  const selectedKey = `${kind}:${form.field}`
  const selectedOption =
    options.find((option) => option.key === selectedKey) ??
    (form.field ? { key: selectedKey, label: form.field, kind, value: form.field } : undefined)
  // 编辑一条旧标准时，当前字段可能不在本次运行的观测里；把它作为合成选项显示，
  // 避免下拉框空白（值仍然可保存）。
  const optionList =
    selectedOption && !options.some((option) => option.key === selectedOption.key)
      ? [...options, selectedOption]
      : options

  function applyOption(stepId: string, option: FieldOption | undefined, next: FormState): FormState {
    if (!option) {
      return { ...next, step_id: stepId, predicate: 'field_eq', field: '', expected_text: '' }
    }
    const expected = option.kind === 'present' ? '' : formatExpected(option.sample)
    return {
      ...next,
      step_id: stepId,
      source_run_id: next.source_run_id || runId || '',
      predicate: option.kind === 'status' ? 'status_eq' : option.kind === 'present' ? 'observation_present' : 'field_eq',
      field: option.value,
      expected_text: expected,
      business: businessTouched ? next.business : suggestBusiness(stepId, option, expected),
      standard_id: idTouched ? next.standard_id : slugify(`${stepId}_${option.value}`),
    }
  }

  function chooseStep(stepId: string) {
    const step = steps.find((item) => item.step_id === stepId)
    const option = defaultField(fieldOptions(step))
    setForm((current) => applyOption(stepId, option, current))
    setGuideError(null)
  }

  function chooseField(key: string) {
    const option = options.find((item) => item.key === key)
    setForm((current) => (option ? applyOption(current.step_id, option, current) : current))
    setGuideError(null)
  }

  function openNew() {
    setEditing(null)
    setGuideError(null)
    setBusinessTouched(false)
    setIdTouched(false)
    setAdvancedOpen(false)
    setForm((current) => ({
      ...EMPTY_FORM,
      env_id: current.env_id,
      source_run_id: runId ?? '',
    }))
    setFormOpen(true)
  }

  const startEdit = (row: StandardRow) => {
    setEditing(row.standard_id)
    setFormOpen(true)
    setAdvancedOpen(false)
    setBusinessTouched(true)
    setIdTouched(true)
    setGuideError(null)
    setForm({
      standard_id: row.standard_id,
      env_id: row.env_id,
      scene: row.scene,
      business: row.business,
      predicate: row.assertion.predicate,
      step_id: row.assertion.step_id,
      field: row.assertion.field,
      expected_text: row.assertion.expected === null || row.assertion.expected === undefined ? '' : formatExpected(row.assertion.expected),
      source_run_id: row.source_run_id,
      path: row.path,
      note: row.note,
    })
    setError(null)
    setNotice(null)
  }

  const submit = async () => {
    setGuideError(null)
    if (!form.standard_id.trim()) {
      setGuideError('标准 ID 不能为空：展开「高级」填一个，或重新选一次核对项让它自动生成。')
      return
    }
    if (!form.env_id.trim()) {
      setGuideError('先选一个被测环境（标准是某个目标上的期望）。')
      return
    }
    if (!form.step_id.trim() || !form.field.trim()) {
      setGuideError('先选步骤和核对项，或者展开「高级」手工填。')
      return
    }
    if (!form.business.trim()) {
      setGuideError('用一句话写下这条标准（会显示在结论页和知识档案里）。')
      return
    }
    let expectedValue: unknown = null
    if (form.predicate !== 'observation_present') {
      const expected = parseExpected(form.expected_text)
      if ('error' in expected) {
        setGuideError(expected.error)
        return
      }
      expectedValue = expected.value
    }
    const sourceRun = form.source_run_id.trim() || runId || ''
    if (!sourceRun) {
      setGuideError('缺来源运行：先在对话里跑一次，或在「高级」里填来源 run。')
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
        expected: expectedValue,
      },
      source_run_id: sourceRun,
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

  const expectedInput = (
    <div className="flex items-end gap-2">
      <input
        value={form.expected_text}
        onChange={(event) => {
          const value = event.target.value
          setForm((current) => ({
            ...current,
            expected_text: value,
            business: businessTouched
              ? current.business
              : selectedOption
                ? suggestBusiness(current.step_id, selectedOption, value)
                : current.business,
          }))
        }}
        placeholder="例如 PAID、201、true"
        className={cx(inputClass, 'font-mono text-xs')}
      />
      {selectedOption?.sample !== undefined ? (
        <button
          type="button"
          onClick={() =>
            setForm((current) => ({
              ...current,
              expected_text: formatExpected(selectedOption.sample),
              business: businessTouched
                ? current.business
                : suggestBusiness(current.step_id, selectedOption, formatExpected(selectedOption.sample)),
            }))
          }
          className="shrink-0 border border-night-500 px-2 py-1 text-xs text-text-secondary hover:text-text-primary"
        >
          用当前值
        </button>
      ) : null}
    </div>
  )

  return (
    <div className="mx-auto flex w-full max-w-[1400px] flex-col gap-4">
      <header className="flex flex-wrap items-baseline gap-x-3 gap-y-1">
        <h1 className="text-lg font-semibold text-text-primary">标准库</h1>
        <span className="text-sm text-text-secondary">
          标准 = 你确认过的判定标准（期望）；下次起草自动沿用。命中是评估结果，不是"已验证"。
        </span>
        <button
          type="button"
          onClick={openNew}
          className="ml-auto border border-night-500 px-3 py-1.5 text-sm text-text-secondary transition-colors duration-300 ease-base hover:border-neon-cyan hover:text-text-primary"
        >
          新建标准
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
          <div className="flex flex-wrap items-baseline gap-x-3 border-b border-night-600 px-3 py-2">
            <h2 className="text-sm text-text-primary">{editing ? `编辑标准 · ${editing}` : '新建标准'}</h2>
            <span className="text-xs text-text-tertiary">
              从一次运行里挑步骤和值，业务表达自动生成；不用懂谓词和 JSON 路径。
            </span>
            <button
              type="button"
              onClick={() => {
                setFormOpen(false)
                setEditing(null)
                setForm(EMPTY_FORM)
              }}
              className="ml-auto border border-night-500 px-2 py-0.5 text-xs text-text-secondary hover:text-text-primary"
            >
              取消
            </button>
          </div>

          {!runId ? (
            <p className="border-b border-night-600 bg-night-700 px-3 py-2 text-xs text-led-warn">
              当前没有选中的运行：先在对话里跑一次，或展开下面的「高级」手工填写。
            </p>
          ) : null}

          <p className="border-b border-night-600 px-3 py-1.5 font-mono text-xs text-text-tertiary">
            来源运行 {form.source_run_id || runId || '—'} · 被测环境 {form.env_id || '未选'}
          </p>

          <div className="grid gap-3 px-3 py-3 sm:grid-cols-2">
            <label className="flex flex-col gap-1 text-xs text-text-secondary">
              场景（这次在测什么）
              <input
                value={form.scene}
                onChange={(event) => setForm({ ...form, scene: event.target.value })}
                placeholder={
                  sceneHint ? `${sceneHint.slice(0, 40)}${sceneHint.length > 40 ? '…' : ''}` : '例如：下单主链路'
                }
                className={inputClass}
              />
            </label>

            <label className="flex flex-col gap-1 text-xs text-text-secondary">
              步骤（要核对哪一步）
              <select
                value={form.step_id}
                onChange={(event) => chooseStep(event.target.value)}
                disabled={steps.length === 0}
                className={inputClass}
              >
                <option value="">{steps.length === 0 ? '当前没有可选的运行步骤' : '选择一步…'}</option>
                {steps.map((step) => (
                  <option key={step.step_id} value={step.step_id}>
                    {step.step_id} · {step.tool}
                  </option>
                ))}
              </select>
            </label>

            <label className="flex flex-col gap-1 text-xs text-text-secondary">
              核对什么（这一步的哪个结果）
              <select
                value={selectedOption?.key ?? ''}
                onChange={(event) => chooseField(event.target.value)}
                disabled={optionList.length === 0}
                className={inputClass}
              >
                <option value="">{optionList.length === 0 ? '先选一个有观测的步骤' : '选择核对项…'}</option>
                {optionList.map((option) => (
                  <option key={option.key} value={option.key}>
                    {option.label}
                    {option.sample !== undefined ? `（当前：${sampleLabel(option.sample)}）` : ''}
                  </option>
                ))}
              </select>
            </label>

            {kind === 'present' ? (
              <div className="flex flex-col gap-1 text-xs text-text-secondary">
                判定
                <p className="border border-night-500 bg-night-900 px-2 py-1.5 text-sm text-text-primary">
                  这个观测在场就算命中；不需要期望值。
                </p>
              </div>
            ) : (
              <label className="flex flex-col gap-1 text-xs text-text-secondary">
                期望（它应该是多少）
                {expectedInput}
              </label>
            )}

            <label className="flex flex-col gap-1 text-xs text-text-secondary sm:col-span-2">
              业务表达（给人看的一句话）
              <input
                value={form.business}
                onChange={(event) => {
                  setBusinessTouched(true)
                  setForm({ ...form, business: event.target.value })
                }}
                placeholder="例如：订单终态 = 已支付"
                className={inputClass}
              />
            </label>
          </div>

          {guideError ? (
            <p className="mx-3 mb-2 border border-led-warn/40 bg-led-warn/10 px-2 py-1.5 text-xs text-led-warn">
              {guideError}
            </p>
          ) : null}

          <details
            className="border-t border-night-600"
            open={advancedOpen}
            onToggle={(event) => setAdvancedOpen((event.target as HTMLDetailsElement).open)}
          >
            <summary className="cursor-pointer px-3 py-2 text-xs text-text-tertiary hover:text-text-secondary">
              高级：原始字段（一般不用改；predicate / 路径 / 来源 run）
            </summary>
            <div className="grid gap-3 px-3 pb-3 sm:grid-cols-2">
              <label className="flex flex-col gap-1 text-xs text-text-secondary">
                标准 ID
                <input
                  value={form.standard_id}
                  onChange={(event) => {
                    setIdTouched(true)
                    setForm({ ...form, standard_id: event.target.value })
                  }}
                  disabled={Boolean(editing)}
                  placeholder="order_paid"
                  className={cx(inputClass, editing && 'opacity-60')}
                />
              </label>
              <label className="flex flex-col gap-1 text-xs text-text-secondary">
                被测环境
                <select
                  value={form.env_id}
                  onChange={(event) => setForm({ ...form, env_id: event.target.value })}
                  className={inputClass}
                >
                  <option value="">选择环境…</option>
                  {envs.map((env) => (
                    <option key={env.env_id} value={env.env_id}>
                      {env.env_id} · {env.name}
                    </option>
                  ))}
                </select>
              </label>
              <label className="flex flex-col gap-1 text-xs text-text-secondary">
                谓词
                <select
                  value={form.predicate}
                  onChange={(event) => {
                    const predicate = event.target.value
                    setForm((current) => ({ ...current, predicate, expected_text: predicate === 'observation_present' ? '' : current.expected_text }))
                  }}
                  className={inputClass}
                >
                  {PREDICATES.map((predicate) => (
                    <option key={predicate} value={predicate}>
                      {PREDICATE_LABEL[predicate]}（{predicate}）
                    </option>
                  ))}
                </select>
              </label>
              <label className="flex flex-col gap-1 text-xs text-text-secondary">
                步 ID
                <input
                  value={form.step_id}
                  onChange={(event) => setForm({ ...form, step_id: event.target.value })}
                  className={cx(inputClass, 'font-mono text-xs')}
                />
              </label>
              <label className="flex flex-col gap-1 text-xs text-text-secondary">
                字段 / 观测名
                <input
                  value={form.field}
                  onChange={(event) => setForm({ ...form, field: event.target.value })}
                  className={cx(inputClass, 'font-mono text-xs')}
                />
              </label>
              <label className="flex flex-col gap-1 text-xs text-text-secondary">
                期望值（JSON 或字符串）
                <input
                  value={form.expected_text}
                  onChange={(event) => setForm({ ...form, expected_text: event.target.value })}
                  className={cx(inputClass, 'font-mono text-xs')}
                />
              </label>
              <label className="flex flex-col gap-1 text-xs text-text-secondary">
                来源 run
                <input
                  value={form.source_run_id}
                  onChange={(event) => setForm({ ...form, source_run_id: event.target.value })}
                  placeholder="run_xxxx"
                  className={cx(inputClass, 'font-mono text-xs')}
                />
              </label>
              <label className="flex flex-col gap-1 text-xs text-text-secondary">
                关联路径（可选，如 /users）
                <input
                  value={form.path}
                  onChange={(event) => setForm({ ...form, path: event.target.value })}
                  placeholder="/users"
                  className={cx(inputClass, 'font-mono text-xs')}
                />
              </label>
              <label className="flex flex-col gap-1 text-xs text-text-secondary sm:col-span-2">
                备注
                <input
                  value={form.note}
                  onChange={(event) => setForm({ ...form, note: event.target.value })}
                  className={inputClass}
                />
              </label>
            </div>
          </details>

          <div className="flex gap-2 border-t border-night-600 px-3 py-2">
            <button
              type="button"
              onClick={() => void submit()}
              disabled={busy}
              className="border border-neon-cyan/60 px-3 py-1 text-xs text-neon-cyan transition-colors duration-300 ease-base hover:bg-neon-cyan/10 disabled:opacity-60"
            >
              {editing ? '保存修改' : '入库'}
            </button>
            <span className="ml-auto self-center text-xs text-text-tertiary">
              命中是评估事实；入库与本次通过与否无关。
            </span>
          </div>
        </section>
      ) : null}

      <section className="border border-night-500 bg-night-800">
        <h2 className="border-b border-night-600 px-3 py-2 text-xs text-text-secondary">
          标准清单（{rows.length}）
        </h2>
        {rows.length === 0 ? (
          <p className="px-3 py-6 text-center text-sm text-text-tertiary">
            还没有标准。确认卡入库（勾选"保存为标准"）或点右上角「新建标准」。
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
                  <span className="text-xs text-text-primary">{row.business}</span>
                  <span className="border border-night-500 px-1.5 py-0.5 font-mono text-xs text-text-tertiary">
                    {row.assertion ? (PREDICATE_LABEL[row.assertion.predicate] ?? row.assertion.predicate) : '—'} ·{' '}
                    {row.assertion?.step_id}
                    {row.assertion?.field ? ` · ${row.assertion.field}` : ''}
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
