import type { Config } from 'tailwindcss'

/**
 * SYS.CONSOLE tokens. One typeface (Geist) plus Geist Mono for data; flat
 * near-black surfaces; a single signal green for state and live traffic.
 * Every colour is a CSS variable so the palette stays one file.
 */
export default {
  content: ['./index.html', './src/**/*.{ts,tsx}'],
  theme: {
    extend: {
      colors: {
        night: {
          900: 'rgb(var(--night-900) / <alpha-value>)',
          800: 'rgb(var(--night-800) / <alpha-value>)',
          700: 'rgb(var(--night-700) / <alpha-value>)',
          600: 'rgb(var(--night-600) / <alpha-value>)',
          500: 'rgb(var(--night-500) / <alpha-value>)',
        },
        neon: {
          magenta: 'rgb(var(--neon-magenta) / <alpha-value>)',
          cyan: 'rgb(var(--neon-cyan) / <alpha-value>)',
          amber: 'rgb(var(--neon-amber) / <alpha-value>)',
          violet: 'rgb(var(--neon-violet) / <alpha-value>)',
        },
        led: {
          off: 'rgb(var(--led-off) / <alpha-value>)',
          flow: 'rgb(var(--led-flow) / <alpha-value>)',
          live: 'rgb(var(--led-live) / <alpha-value>)',
          ok: 'rgb(var(--led-ok) / <alpha-value>)',
          warn: 'rgb(var(--led-warn) / <alpha-value>)',
          bad: 'rgb(var(--led-bad) / <alpha-value>)',
          human: 'rgb(var(--led-human) / <alpha-value>)',
        },
        text: {
          primary: 'rgb(var(--text-primary) / <alpha-value>)',
          secondary: 'rgb(var(--text-secondary) / <alpha-value>)',
          tertiary: 'rgb(var(--text-tertiary) / <alpha-value>)',
        },
      },
      fontFamily: {
        display: ['Geist Variable', 'Geist', 'Microsoft YaHei', 'system-ui', 'sans-serif'],
        sans: ['Geist Variable', 'Geist', 'Microsoft YaHei', 'system-ui', 'sans-serif'],
        mono: ['Geist Mono', 'Cascadia Mono', 'Consolas', 'Microsoft YaHei', 'ui-monospace', 'monospace'],
      },
      transitionTimingFunction: {
        base: 'cubic-bezier(0.22,1,0.36,1)',
      },
      keyframes: {
        'led-pulse': {
          '0%': { opacity: '1', transform: 'scale(1)' },
          '35%': { opacity: '0.32', transform: 'scale(0.72)' },
          '100%': { opacity: '1', transform: 'scale(1)' },
        },
        'led-breathe': {
          '0%, 100%': { opacity: '1' },
          '50%': { opacity: '0.45' },
        },
        'neon-in': {
          '0%': { opacity: '0', transform: 'translateY(2px)' },
          '60%': { opacity: '0.7' },
          '100%': { opacity: '1', transform: 'translateY(0)' },
        },
        caret: {
          '0%, 49%': { opacity: '1' },
          '50%, 100%': { opacity: '0' },
        },
      },
      animation: {
        'led-pulse': 'led-pulse 420ms cubic-bezier(0.22,1,0.36,1)',
        'led-breathe': 'led-breathe 1.8s cubic-bezier(0.22,1,0.36,1) infinite',
        'neon-in': 'neon-in 360ms cubic-bezier(0.22,1,0.36,1)',
        caret: 'caret 1.1s steps(1, end) infinite',
      },
    },
  },
  plugins: [],
} satisfies Config
