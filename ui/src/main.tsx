import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import '@fontsource/orbitron/500.css'
import '@fontsource/orbitron/700.css'
import '@fontsource/rajdhani/400.css'
import '@fontsource/rajdhani/500.css'
import '@fontsource/rajdhani/600.css'
import '@fontsource-variable/jetbrains-mono'
import './index.css'
import App from './App'
import { applyInitialTheme } from './lib/theme'

// React 挂载前同步定主题，避免首帧闪烁（index.html 的 dark 是无 JS 缺省）。
applyInitialTheme()

const container = document.getElementById('root')
if (!container) throw new Error('root element missing')

createRoot(container).render(
  <StrictMode>
    <App />
  </StrictMode>,
)
