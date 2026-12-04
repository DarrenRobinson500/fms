import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'

export default defineConfig(({ command }) => ({
  base: command === 'serve' ? '/auth/' : '/static/auth/',
  plugins: [react()],
  // frontend/shared imports react from outside this app: use this app's copy.
  resolve: { dedupe: ['react', 'react-dom'] },
  build: {
    outDir: '../../staticfiles/auth',
    emptyOutDir: true,
  },
  server: {
    port: 5277,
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
