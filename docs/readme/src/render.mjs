// banner.html, architecture.html 을 README 이미지(2배 해상도 PNG)로 뽑습니다.
// 처음 한 번: npm i -D playwright && npx playwright install chromium
// 실행 (Windows PowerShell 도 동일): node docs/readme/src/render.mjs
import { chromium } from 'playwright'
import { fileURLToPath, pathToFileURL } from 'node:url'
import path from 'node:path'

const here = path.dirname(fileURLToPath(import.meta.url))
const out = path.resolve(here, '..')
const jobs = [['banner.html', 'banner.png', 1280, 420], ['architecture.html', 'architecture.png', 1600, 1060]]

const browser = await chromium.launch()
for (const [src, png, w, h] of jobs) {
  const page = await browser.newPage({ viewport: { width: w, height: h }, deviceScaleFactor: 2 })
  await page.goto(pathToFileURL(path.join(here, src)).href)
  await page.evaluate(() => document.fonts.ready)
  await page.locator('.card').screenshot({ path: path.join(out, png), omitBackground: true })
  console.log('저장:', path.join(out, png))
  await page.close()
}
await browser.close()
