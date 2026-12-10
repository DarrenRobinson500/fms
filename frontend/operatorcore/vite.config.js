import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'

export default defineConfig(({ command }) => ({
  base: command === 'serve' ? '/operator/' : '/static/operator/',
  // The tab icons, the same for every app.
  publicDir: '../shared/public',
  plugins: [react()],
  // frontend/shared imports react from outside this app: use this app's copy.
  resolve: { dedupe: ['react', 'react-dom'] },
  build: {
    outDir: '../../staticfiles/operator',
    emptyOutDir: true,
  },
  server: {
    port: 5278,
    strictPort: true,
    proxy: {
      '/api': { target: 'http://127.0.0.1:8100', changeOrigin: true },
      '/ws': { target: 'ws://127.0.0.1:8100', ws: true },
    },
  },
  test: {
    environment: 'jsdom',
    globals: true,
  },
}))
