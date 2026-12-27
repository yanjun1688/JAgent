import { createContext, useContext } from 'react'

export interface DeveloperModeContextValue {
  devMode: boolean
  setDevMode: (next: boolean) => void
  toggleDevMode: () => void
}

const DEFAULT_VALUE: DeveloperModeContextValue = {
  devMode: false,
  setDevMode: () => {},
  toggleDevMode: () => {},
}

export const DeveloperModeContext =
  createContext<DeveloperModeContextValue>(DEFAULT_VALUE)

export function useDeveloperMode() {
  return useContext(DeveloperModeContext)
}
