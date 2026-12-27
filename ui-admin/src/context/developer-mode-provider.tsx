import { useCallback, useState, type ReactNode } from 'react'
import { DeveloperModeContext } from './developer-mode-context'

const STORAGE_KEY = 'jagent_dev_mode'

function readInitialDevMode(): boolean {
  try {
    return window.localStorage.getItem(STORAGE_KEY) === 'true'
  } catch {
    return false
  }
}

export function DeveloperModeProvider({ children }: { children: ReactNode }) {
  const [devMode, setDevModeState] = useState<boolean>(readInitialDevMode)

  const setDevMode = useCallback((next: boolean) => {
    setDevModeState(next)
    try {
      window.localStorage.setItem(STORAGE_KEY, String(next))
    } catch {
      // ignore storage errors
    }
  }, [])

  const toggleDevMode = useCallback(() => {
    setDevModeState((prev) => {
      const next = !prev
      try {
        window.localStorage.setItem(STORAGE_KEY, String(next))
      } catch {
        // ignore storage errors
      }
      return next
    })
  }, [])

  return (
    <DeveloperModeContext.Provider
      value={{ devMode, setDevMode, toggleDevMode }}
    >
      {children}
    </DeveloperModeContext.Provider>
  )
}
