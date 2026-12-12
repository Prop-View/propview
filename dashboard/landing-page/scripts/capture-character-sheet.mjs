// Screenshot the dev-only design sheet (/dev/characters) for review.
//   npm run dev  then  node landing-page/scripts/capture-character-sheet.mjs [baseURL] [outfile]
import { chromium } from '@playwright/test'
const base = process.argv[2] || 'http://localhost:5173'
const out = process.argv[3] || 'character-sheet.png'
const browser = await chromium.launch()
const page = await browser.newPage({ viewport: { width: 1400, height: 900 }, deviceScaleFactor: 1 })
const errors = []
page.on('pageerror', (e) => errors.push(e.message))
await page.goto(`${base}/dev/characters`, { waitUntil: 'networkidle' })
await page.waitForTimeout(600)
await page.screenshot({ path: out, fullPage: true })
console.log('sheet ->', out, errors.length ? `errors: ${errors.join(' | ')}` : 'no errors')
await browser.close()
