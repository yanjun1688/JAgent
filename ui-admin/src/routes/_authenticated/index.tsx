import { createFileRoute, redirect } from '@tanstack/react-router'

/**
 * 首页 = 结论。
 *
 * 产品交付物是"过 / 不过 / 判不了"，不是运行列表。旧的总览页（运行统计）
 * 暂留代码，等结论页补齐"当前环境 / 完成率"后再合并，避免两个首页并存。
 */
export const Route = createFileRoute('/_authenticated/')({
  beforeLoad: () => {
    throw redirect({ to: '/verdicts' })
  },
})
