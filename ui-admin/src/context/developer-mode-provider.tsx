import {
  createContext,
  useCallback,
  useContext,
  useState,
  type ReactNode,
} from 'react'

const STORAGE_KEY = 'jagent_dev_mode'

interface DeveloperModeContextValue {
  devMode: boolean
  setDevMode: (next: boolean) => void
  toggleDevMode: () => void
}

const DEFAULT_VALUE: DeveloperModeContextValue = {
  devMode: false,
  setDevMode: () => {},
  toggleDevMode: () => {},
}

const DeveloperModeContext =
  createContext<DeveloperModeContextValue>(DEFAULT_VALUE)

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

export function useDeveloperMode() {
  return useContext(DeveloperModeContext)
}
