// dist-single 의 index.html 에 CSS · JS 를 직접 넣어 html 한 파일로 만듭니다.
import { readdirSync, readFileSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'
const dir = 'dist-single'
const out = process.argv[2] || join(dir, 'PTSD.html')
let html = readFileSync(join(dir, 'index.html'), 'utf8')
html = html.replace(/<link rel="stylesheet"[^>]*href="\.\/([^"]+)"[^>]*>/g, (_, f) => `<style>${readFileSync(join(dir, f), 'utf8')}</style>`)
html = html.replace(/<script type="module"[^>]*src="\.\/([^"]+)"[^>]*><\/script>/g, (_, f) =>
  `<script type="module">${readFileSync(join(dir, f), 'utf8').replace(/<\/script/gi, '<\\/script')}</script>`)
// 심사위원 사진: 한 파일로 열어도 보이게 data URI로 넣음 (public/avatars/*.jpg)
const avatars = Object.fromEntries(readdirSync('public/avatars').filter((f) => /^[mf]\d-(friendly|neutral|hostile)\.jpg$/.test(f)).map((f) => [f.replace('.jpg', ''), 'data:image/jpeg;base64,' + readFileSync(join('public/avatars', f)).toString('base64')]))
html = html.replace('<script type="module">', `<script>window.__PTSD_AVATARS=${JSON.stringify(avatars)}</script><script type="module">`)
html = html.replace(/<link rel="icon"[^>]*>/, `<link rel="icon" href="data:image/svg+xml;base64,${readFileSync('public/favicon.svg').toString('base64')}">`)
writeFileSync(out, html)
console.log('saved', out, (html.length / 1048576).toFixed(1) + 'MB')
