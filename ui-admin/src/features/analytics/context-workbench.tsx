import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Layers, Scissors } from 'lucide-react'
import { toast } from 'sonner'
import {
  api,
  friendlyErrorMessage,
  type ContextSessionInspect,
} from '@/lib/jagent'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card'

export function ContextWorkbench() {
  const queryClient = useQueryClient()
  const [selectedId, setSelectedId] = useState('')

  const sessionsQuery = useQuery({
    queryKey: ['context-sessions'],
    queryFn: () => api.contextSessions(),
  })

  const sessions = sessionsQuery.data?.sessions ?? []

  const selected: ContextSessionInspect | undefined =
    sessions.find((s) => s.session_id === selectedId) ?? sessions[0]

  const compactMutation = useMutation({
    mutationFn: (sessionId: string) => api.compactContextSession(sessionId),
    onSuccess: (res) => {
      if (res.compacted) {
        toast.success(
          `压缩完成：折叠 ${res.compacted_events} 条事件，预计节省 ${res.tokens_saved_est} tokens`
        )
      } else {
        toast.info('当前会话尚无需要压缩的历史事件')
      }
      void queryClient.invalidateQueries({ queryKey: ['context-sessions'] })
    },
    onError: (err) => {
      toast.error(friendlyErrorMessage(err))
    },
  })

  if (sessionsQuery.isError) {
    return (
      <div className='flex items-center justify-between rounded-md border border-destructive/40 bg-destructive/5 px-3 py-2 text-xs text-destructive'>
        <span>
          加载 DSH 上下文会话失败：{friendlyErrorMessage(sessionsQuery.error)}
        </span>
        <Button
          size='sm'
          variant='outline'
          onClick={() => void sessionsQuery.refetch()}
        >
          重试
        </Button>
      </div>
    )
  }

  return (
    <div className='grid grid-cols-1 gap-4 lg:grid-cols-12'>
      <Card className='lg:col-span-4'>
        <CardHeader className='pb-3'>
          <CardTitle className='flex items-center gap-2 text-sm'>
            <Layers className='size-4 text-primary' />
            上下文会话列表 ({sessions.length})
          </CardTitle>
        </CardHeader>
        <CardContent className='space-y-2'>
          {sessions.length === 0 ? (
            <p className='text-xs text-muted-foreground'>
              暂无上下文装配记录。触发 API Studio 合规审计 / 用例生成 / AI 诊断或 AIOps 故障调查后，将在此展示 DSH 上下文快照。
            </p>
          ) : (
            sessions.map((item) => {
              const active = selected?.session_id === item.session_id
              return (
                <button
                  key={item.session_id}
                  type='button'
                  onClick={() => setSelectedId(item.session_id)}
                  className={`w-full rounded-md border p-2.5 text-left transition-colors ${
                    active
                      ? 'border-primary bg-primary/5'
                      : 'border-border hover:bg-muted/50'
                  }`}
                >
                  <div className='flex items-center justify-between gap-2'>
                    <span className='truncate font-mono text-xs font-medium'>
                      {item.session_id}
                    </span>
                    <Badge variant='outline' className='font-mono text-[10px]'>
                      {item.latest_prefix_hash || 'none'}
                    </Badge>
                  </div>
                  <div className='mt-1.5 flex flex-wrap gap-2 text-[11px] text-muted-foreground'>
                    <span>请求 {item.requests_count}</span>
                    <span>~{item.total_tokens_est} tokens</span>
                    <span>压缩 {item.compactions_count} 次</span>
                  </div>
                </button>
              )
            })
          )}
        </CardContent>
      </Card>

      <Card className='lg:col-span-8'>
        <CardHeader className='flex flex-row items-center justify-between pb-3'>
          <div>
            <CardTitle className='font-mono text-sm'>
              {selected ? selected.session_id : '未选择会话'}
            </CardTitle>
            {selected ? (
              <div className='mt-1.5 flex flex-wrap items-center gap-2 text-xs text-muted-foreground'>
                <Badge variant='secondary' className='font-mono'>
                  Prefix Hash: {selected.latest_prefix_hash || 'N/A'}
                </Badge>
                <span>唯一前缀数：{selected.unique_prefix_hashes}</span>
                <span>总事件：{selected.events_count}</span>
                <span>估算 Token：{selected.total_tokens_est}</span>
              </div>
            ) : null}
          </div>
          {selected ? (
            <Button
              size='sm'
              variant='outline'
              disabled={compactMutation.isPending}
              onClick={() => compactMutation.mutate(selected.session_id)}
            >
              <Scissors className='size-3.5' />
              {compactMutation.isPending
                ? '压缩中...'
                : '执行非破坏性压缩 (/compact)'}
            </Button>
          ) : null}
        </CardHeader>
        <CardContent className='space-y-4'>
          {selected ? (
            <>
              <div>
                <h3 className='mb-2 text-xs font-semibold text-muted-foreground'>
                  System Prompt 分段装配明细（静态前缀优先，动态尾部隔离）
                </h3>
                <div className='overflow-x-auto rounded-md border'>
                  <table className='w-full text-left text-xs'>
                    <thead className='bg-muted/50 text-muted-foreground'>
                      <tr>
                        <th className='px-3 py-2 font-medium'>分段名</th>
                        <th className='px-3 py-2 font-medium'>Order</th>
                        <th className='px-3 py-2 font-medium'>缓存层级</th>
                        <th className='px-3 py-2 font-medium'>字符数</th>
                        <th className='px-3 py-2 font-medium'>估算 Tokens</th>
                      </tr>
                    </thead>
                    <tbody className='divide-y'>
                      {selected.sections.map((sec) => (
                        <tr key={`${sec.order}-${sec.name}`}>
                          <td className='px-3 py-2 font-mono'>{sec.name}</td>
                          <td className='px-3 py-2 font-mono'>{sec.order}</td>
                          <td className='px-3 py-2'>
                            <Badge
                              variant={sec.is_dynamic ? 'outline' : 'secondary'}
                            >
                              {sec.is_dynamic ? '动态尾部' : '静态前缀'}
                            </Badge>
                          </td>
                          <td className='px-3 py-2 font-mono'>{sec.chars}</td>
                          <td className='px-3 py-2 font-mono'>
                            {sec.tokens_est}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </div>

              <div>
                <h3 className='mb-2 text-xs font-semibold text-muted-foreground'>
                  派生历史预览（project_derived_history · 共{' '}
                  {selected.derived_messages_count} 条）
                </h3>
                {selected.derived_preview.length === 0 ? (
                  <p className='text-xs text-muted-foreground'>
                    暂无派生历史消息或尚未触发压缩摘要。
                  </p>
                ) : (
                  <div className='space-y-2'>
                    {selected.derived_preview.map((msg, idx) => (
                      <div
                        key={`${msg.role}-${idx}`}
                        className='rounded-md border bg-muted/30 p-2.5 text-xs'
                      >
                        <div className='mb-1 font-mono text-[11px] font-semibold text-primary'>
                          {msg.role}
                        </div>
                        <pre className='whitespace-pre-wrap font-sans text-xs text-foreground'>
                          {msg.content}
                        </pre>
                      </div>
                    ))}
                  </div>
                )}
              </div>
            </>
          ) : (
            <p className='text-xs text-muted-foreground'>
              请在左侧选择一个上下文会话以查看分段构成与前缀缓存哈希。
            </p>
          )}
        </CardContent>
      </Card>
    </div>
  )
}
