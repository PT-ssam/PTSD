// 한 파일짜리 html 빌드용 설정: npm run build:single
// 스크립트를 한 덩어리로 묶고, 글꼴 · 그림을 모두 파일 안에 넣습니다. 묶은 뒤 scripts/inline.mjs 가 index.html 하나로 합칩니다.
import { defineConfig } from 'vite'
import vue from '@vitejs/plugin-vue'

import { fileURLToPath } from 'node:url'

export default defineConfig({
  plugins: [vue()],
  resolve: { alias: { 'pretendard/dist/web/static/pretendard.css': fileURLToPath(new URL('./src/styles/font-single.css', import.meta.url)) } },
  base: './',
  define: { 'import.meta.env.VITE_SINGLE': 'true' },
  build: {
    outDir: 'dist-single',
    assetsInlineLimit: 100_000_000,
    cssCodeSplit: false,
    modulePreload: false,
    rollupOptions: { output: { inlineDynamicImports: true } },
  },
})
