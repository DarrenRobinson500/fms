import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'

export default defineConfig(({ command }) => ({
  base: command === 'serve' ? '/operator/' : '/static/operator/',
  plugins: [react()],
  build: {
    outDir: '../../staticfiles/operator',
    emptyOutDir: true,
  },
  server: {
    port: 5278,
    strictPort: true,
    proxy: {
      '/api': { target: 'http://127.0.0.1:8100', changeOrigin: true },
    },
  },
  test: {
    environment: 'jsdom',
    globals: true,
  },
}))
