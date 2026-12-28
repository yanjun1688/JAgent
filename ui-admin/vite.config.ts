/// <reference types="vitest/config" />
import path from 'path'
import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'
import tailwindcss from '@tailwindcss/vite'
import { tanstackRouter } from '@tanstack/router-plugin/vite'
import { playwright } from '@vitest/browser-playwright'

const BACKEND = 'http://127.0.0.1:8021'

const proxyWithHtmlBypass = {
  target: BACKEND,
  bypass(req: { headers?: { accept?: string } }) {
    if (req.headers?.accept?.includes('text/html')) {
      return '/index.html'
    }
    return undefined
  },
}

// https://vite.dev/config/
export default defineConfig({
  plugins: [
    tanstackRouter({
      target: 'react',
      autoCodeSplitting: true,
    }),
    react(),
    tailwindcss(),
  ],
  resolve: {
    alias: {
      '@': path.resolve(__dirname, './src'),
    },
  },
  // 组件测试直接 import react-query；不预打包会在首次运行时触发依赖优化 + 重载，
  // 表现为 "Invalid hook call" 的假失败（冷缓存首次跑必现）。
  optimizeDeps: {
    include: ['@tanstack/react-query'],
  },
  server: {
    // 显式 IPv4：Vite 默认只绑 ::1，127.0.0.1:5273 会连不上（用户踩过）。
    host: '127.0.0.1',
    port: 5273,
    strictPort: true,
    proxy: {
      '/api': BACKEND,
      '/chat': BACKEND,
      '/runs': proxyWithHtmlBypass,
      '/healthz': BACKEND,
      // PES 原生端点（事件 / 写回 / 记忆 / 模型视角）：`npm run dev` 也走同源代理，
      // 否则 Vite 的 SPA 回退会给 index.html（200 HTML），前端解析直接报错。
      '/requests': BACKEND,
      '/jobs': proxyWithHtmlBypass,
      '/sessions': proxyWithHtmlBypass,
      '/capabilities': BACKEND,
    },
  },
  preview: {
    port: 5273,
    strictPort: true,
  },
  test: {
    silent: 'passed-only',
    unstubEnvs: true,
    browser: {
      enabled: true,
      provider: playwright(),
      instances: [{ browser: 'chromium' }],
    },
    coverage: {
      exclude: [
        'src/components/ui/**',
        'src/assets/**',
        'src/tanstack-table.d.ts',
        'src/routeTree.gen.ts',
        'src/test-utils/**',
        'src/routes/**',
      ],
    },
  },
})
