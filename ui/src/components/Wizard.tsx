import { useState } from 'react'
import { CheckCircle, X } from '@phosphor-icons/react'
import { cx } from '../lib/cx'

/**
 * 首次使用向导（PRD F11，三步）：添加被测环境 → 说第一句话 → 读懂结论页标签。
 * 完成或跳过后写 localStorage，不再出现（纯 UI 状态，不进服务端）。
 */

const WIZARD_DONE_KEY = 'jagent.wizard.v1.done'

export function wizardDone(): boolean {
  try {
    return window.localStorage.getItem(WIZARD_DONE_KEY) === '1'
  } catch {
    return true // 隐私模式等拿不到 localStorage：按已完成处理，不打扰
  }
}

function markWizardDone(): void {
  try {
    window.localStorage.setItem(WIZARD_DONE_KEY, '1')
  } catch {
    // 拿不到就算了：向导只是引导，不是数据。
  }
}

const STEPS = [
  {
    title: '① 添加被测环境',
    body: '到「被测环境」页填地址与鉴权。凭据只存在服务端档案里，页面和对话里永远看不到它。',
    hint: '顶部导航 → 被测环境',
  },
  {
    title: '② 说第一句话',
    body: '回工作台，用业务语言说你要测什么（例如"下个单，看看主链路有没有通"）。探索、执行、判定都是平台的事。',
    hint: '顶部导航 → 工作台',
  },
  {
    title: '③ 读懂结论页标签',
    body: '机器核对 = 代码按工具合同核对；关系核对/已确认标准 = 你确认过的判定标准，代码求值；AI 参考 = 模型的话，仅供参考；待签发 = 系统判不了的，归你拍板。',
    hint: '每条结论都标着"怎么判出来的"',
  },
] as const

export function Wizard({
  onGoEnvironments,
  onGoWorkbench,
  onClose,
}: {
  onGoEnvironments: () => void
  onGoWorkbench: () => void
  onClose: () => void
}) {
  const [step, setStep] = useState(0)
  const finish = () => {
    markWizardDone()
    onClose()
  }

  return (
    <div className="absolute inset-0 z-30 flex items-center justify-center bg-night-900/80 px-4">
      <div className="w-full max-w-[560px] border border-neon-cyan/40 bg-night-800 shadow-2xl">
        <div className="flex items-center justify-between border-b border-night-600 px-4 py-2.5">
          <span className="font-display text-sm font-bold tracking-wide text-text-primary">
            第一次用？三步开工
          </span>
          <button
            type="button"
            onClick={() => {
              finish()
            }}
            aria-label="跳过向导"
            className="text-text-tertiary transition-colors duration-300 ease-base hover:text-text-primary"
          >
            <X size={16} aria-hidden />
          </button>
        </div>
        <div className="flex gap-1 px-4 pt-3">
          {STEPS.map((_, index) => (
            <span
              key={index}
              className={cx(
                'h-0.5 flex-1',
                index <= step ? 'bg-neon-cyan' : 'bg-night-500',
              )}
            />
          ))}
        </div>
        <div className="px-4 py-4">
          <h3 className="text-sm font-bold text-text-primary">{STEPS[step].title}</h3>
          <p className="mt-2 text-sm leading-6 text-text-secondary">{STEPS[step].body}</p>
          <p className="mt-2 font-mono text-[11px] text-text-tertiary">{STEPS[step].hint}</p>
        </div>
        <div className="flex items-center gap-2 border-t border-night-600 px-4 py-2.5">
          {step > 0 ? (
            <button
              type="button"
              onClick={() => setStep(step - 1)}
              className="border border-night-500 px-3 py-1 text-xs text-text-secondary hover:text-text-primary"
            >
              上一步
            </button>
          ) : null}
          <span className="ml-auto flex gap-2">
            <button
              type="button"
              onClick={() => {
                finish()
              }}
              className="border border-night-500 px-3 py-1 text-xs text-text-tertiary hover:text-text-primary"
            >
              跳过
            </button>
            {step < STEPS.length - 1 ? (
              <button
                type="button"
                onClick={() => {
                  if (step === 0) onGoEnvironments()
                  setStep(step + 1)
                }}
                className="border border-neon-cyan/60 px-3 py-1 text-xs text-neon-cyan hover:bg-neon-cyan/10"
              >
                下一步
              </button>
            ) : (
              <button
                type="button"
                onClick={() => {
                  finish()
                  onGoWorkbench()
                }}
                className="flex items-center gap-1.5 border border-led-ok/50 px-3 py-1 text-xs text-led-ok hover:bg-led-ok/10"
              >
                <CheckCircle size={13} aria-hidden />
                完成，开工
              </button>
            )}
          </span>
        </div>
      </div>
    </div>
  )
}
