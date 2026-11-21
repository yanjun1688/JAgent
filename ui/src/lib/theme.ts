/**
 * 白天 / 夜晚主题（纯展示状态，不进后端、不发明运行时没报告的东西）。
 *
 * 颜色全部走 index.css 的变量组：night-* 是"表面槽位"（暗色主题里是深蓝夜，
 * 亮色主题里是纸面白），组件里的 Tailwind 类名一个都不用改。index.html 的
 * data-theme="dark" 是无 JS 时的缺省；这里在 React 挂载前同步覆盖，防闪烁。
 */
export type Theme = 'dark' | 'light'

const STORAGE_KEY = 'jagent-theme'

/** React 挂载前同步应用：localStorage → 系统偏好 → 缺省夜晚（设计原生主题）。 */
export function applyInitialTheme(): Theme {
  const stored = localStorage.getItem(STORAGE_KEY)
  const theme: Theme =
    stored === 'light' || stored === 'dark'
      ? stored
      : window.matchMedia('(prefers-color-scheme: light)').matches
        ? 'light'
        : 'dark'
  document.documentElement.dataset.theme = theme
  return theme
}

/** 切换时持久化：dataset + localStorage 一起写，下次进来还是用户的选择。 */
export function saveTheme(theme: Theme): void {
  document.documentElement.dataset.theme = theme
  localStorage.setItem(STORAGE_KEY, theme)
}
