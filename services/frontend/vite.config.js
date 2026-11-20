import { defineConfig, loadEnv } from 'vite'
import vue from '@vitejs/plugin-vue'

// 개발 서버: 브라우저는 /api 로만 요청하고, vite가 백엔드로 넘겨 줍니다(WebSocket 포함).
// 백엔드 주소는 API_PROXY_TARGET (기본: 로컬 백엔드 8080). VITE_ 로 시작하지 않아 브라우저 번들에는 들어가지 않습니다.
export default defineConfig(({ mode }) => {
  const env = loadEnv(mode, process.cwd(), '')
  const target = env.API_PROXY_TARGET || 'http://localhost:8080'
  return {
    plugins: [vue()],
    server: {
      port: 5173,
      proxy: { '/api': { target, changeOrigin: true, ws: true, secure: true } },
    },
  }
})
