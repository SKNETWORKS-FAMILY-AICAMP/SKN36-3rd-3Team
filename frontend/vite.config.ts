import react from '@vitejs/plugin-react'
import tailwindcss from '@tailwindcss/vite'
import { defineConfig } from 'vite'

export default defineConfig({
  plugins: [react(), tailwindcss()],

  server: {
    proxy: {
      // 사용자 프로필 API → Django
      '/api/profile/': {
        target: 'http://127.0.0.1:8001',
        changeOrigin: false,
      },

      // 기존 API → FastAPI
      '/api': {
        target:
          process.env.VITE_PROXY_TARGET ||
          'http://127.0.0.1:8000',
        changeOrigin: true,
      },
    },
  },
})