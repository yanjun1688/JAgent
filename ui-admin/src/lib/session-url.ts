export function readSessionFromUrl(href = window.location.href): string {
  const url = new URL(href)
  const hash = url.hash || ''
  const qIdx = hash.indexOf('?')
  const hashQuery = qIdx >= 0 ? hash.slice(qIdx + 1) : ''
  const fromHash = new URLSearchParams(hashQuery).get('session')
  if (fromHash) return fromHash
  return url.searchParams.get('session') ?? ''
}

export function buildSessionUrl(
  sid: string,
  href = window.location.href
): string {
  const url = new URL(href)
  url.searchParams.delete('session')
  const rawHash = url.hash || '#/'
  const qIdx = rawHash.indexOf('?')
  const hashPath = qIdx >= 0 ? rawHash.slice(0, qIdx) : rawHash
  const hashParams = new URLSearchParams(
    qIdx >= 0 ? rawHash.slice(qIdx + 1) : ''
  )
  if (sid) {
    hashParams.set('session', sid)
  } else {
    hashParams.delete('session')
  }
  const qs = hashParams.toString()
  url.hash = qs ? `${hashPath}?${qs}` : hashPath
  return url.toString()
}

export function writeSessionToUrl(sid: string) {
  window.history.replaceState(null, '', buildSessionUrl(sid))
}
