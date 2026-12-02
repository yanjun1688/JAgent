import type { ChatReply } from '../lib/api'
import type { ChatMessage } from '../lib/chat'
import { runStatusLabel, runStatusTone } from '../lib/kernel'
import { ConversationPanel } from '../components/ConversationPanel'
import { Led } from '../components/Led'

interface ConversationScreenProps {
  messages: ChatMessage[]
  pending: ChatReply | null
  busy: boolean
  onChoice: (value: string) => void
  sessionTitle: string
  runId: string | null
  runStatus: string | null
  live: boolean
  onCancel?: () => void
}

/**
 * 主视图 = 对话。系统回复直接出现在输入框上方，不再藏进抽屉；
 * 运行过程（环/步骤/事件流/拓扑）在右上角「运行台」抽屉里按需打开。
 */
export function ConversationScreen({
  messages,
  pending,
  busy,
  onChoice,
  sessionTitle,
  runId,
  runStatus,
  live,
  onCancel,
}: ConversationScreenProps) {
  return (
    <div className="flex min-h-0 min-w-0 flex-1 flex-col">
      <div className="flex shrink-0 items-center gap-3 border-b border-night-500 px-6 py-2">
        <span className="rule-label shrink-0">对话</span>
        <span className="min-w-0 flex-1 truncate text-sm text-text-primary">{sessionTitle || '新任务'}</span>
        {runId ? (
          <span className="flex shrink-0 items-center gap-1.5">
            <Led tone={runStatusTone(runStatus)} size="xs" breathe={live} />
            <span className="text-xs text-text-secondary">{runStatusLabel(runStatus)}</span>
            <span className="hidden font-mono text-xs text-text-tertiary md:inline">{runId}</span>
          </span>
        ) : null}

        <div className="ml-auto flex shrink-0 items-center gap-1.5">
          {onCancel ? (
            <button
              type="button"
              onClick={onCancel}
              className="border border-led-bad/50 px-2 py-1 text-xs text-led-bad transition-colors duration-300 ease-base hover:bg-led-bad/10"
            >
              取消任务
            </button>
          ) : null}
        </div>
      </div>

      <ConversationPanel messages={messages} pending={pending} busy={busy} onChoice={onChoice} />

      {!runId ? (
        <p className="shrink-0 border-t border-night-600 px-6 py-1.5 text-xs text-text-tertiary">
          说一句目标开始；运行过程在右上角「过程详情」里，不挡对话。
        </p>
      ) : null}
    </div>
  )
}
