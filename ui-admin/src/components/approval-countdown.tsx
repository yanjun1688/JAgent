import { useEffect, useRef, useState } from 'react'

export function ApprovalCountdown({
  expiresAt,
  onExpire,
}: {
  expiresAt?: number
  onExpire?: () => void
}) {
  const [nowSec, setNowSec] = useState(() => Date.now() / 1000)
  const firedRef = useRef(false)

  useEffect(() => {
    firedRef.current = false
    if (!expiresAt) return
    const timer = window.setInterval(() => {
      const current = Date.now() / 1000
      setNowSec(current)
      if (!firedRef.current && current >= expiresAt) {
        firedRef.current = true
        onExpire?.()
      }
    }, 1000)
    return () => window.clearInterval(timer)
  }, [expiresAt, onExpire])

  if (!expiresAt || expiresAt <= 0) return null
  const remaining = Math.max(0, Math.ceil(expiresAt - nowSec))

  return (
    <span className='text-[11px] font-normal text-amber-700 dark:text-amber-300'>
      {remaining > 0 ? `剩余 ${remaining}s · 超时自动取消` : '已超时，正在取消…'}
    </span>
  )
}
