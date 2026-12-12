// Capture real screens of the Propview dashboard for the marketing page.
// The UI is the actual application; the Admin API is stubbed with SAMPLE data
// (fictional callers, 555 numbers), which the landing page labels as such.
//
//   npm run dev -- --port 5175 &   then   node landing-page/scripts/capture-product-shots.mjs [baseURL]
import { chromium } from '@playwright/test'
import { mkdirSync } from 'node:fs'
import { dirname, join } from 'node:path'
import { fileURLToPath } from 'node:url'

const BASE = process.argv[2] || 'http://127.0.0.1:5175'
const OUT = join(dirname(fileURLToPath(import.meta.url)), '..', 'public', 'landing')
const TENANT = 'sample-agency'
mkdirSync(OUT, { recursive: true })

const day = (offset) => new Date(Date.now() - offset * 86400000).toISOString().slice(0, 10)
const ago = (min) => new Date(Date.now() - min * 60000).toISOString()

const stats = {
  calls_today: 14, total_calls: 312, avg_duration_seconds: 194, conversion_rate: 27,
  hot_leads: 9, active_leads: 41,
  daily_calls: [11, 16, 9, 18, 21, 13, 14].map((calls, i) => ({ date: day(6 - i), calls })),
  daily_bookings: [3, 4, 2, 6, 5, 3, 4].map((booked, i) => ({ date: day(6 - i), booked })),
  lead_priority_counts: { high: 9, medium: 19, low: 13 },
  tool_usage: [],
}
const calls = [
  ['call-sample-1', 'Sample caller A', 248, 'booked', 18, 12],
  ['call-sample-2', 'Sample caller B', 171, 'qualified', 14, 47],
  ['call-sample-3', 'Sample caller C', 96, 'info_only', 8, 95],
  ['call-sample-4', 'Sample caller D', 305, 'booked', 22, 160],
  ['call-sample-5', 'Sample caller E', 132, 'transferred', 11, 240],
].map(([call_id, caller_name, duration_seconds, outcome, total_turns, min], i) => ({
  call_id, caller_name, caller_phone: `+1 555 010${i}`, duration_seconds, outcome,
  analytics_outcome: outcome, total_turns, created_at: ago(min),
}))
const turns = [
  ['caller', 'Hi, I saw a listing online and wanted to ask about three-bedroom houses.'],
  ['agent', 'Happy to help. Are you looking to buy or to rent?'],
  ['caller', 'To buy. Ideally somewhere in the city.'],
  ['agent', 'Got it. Is there a budget range you would like me to stay within?'],
  ['caller', 'We have a pre-approval, so up to that amount.'],
  ['agent', 'I found two homes in the city that match. Would you like to arrange a viewing?'],
  ['caller', 'Yes, Saturday morning would be great.'],
  ['agent', 'You are booked for Saturday at 10:00. I will send a confirmation by text.'],
].map(([speaker, text], i) => ({ id: i + 1, speaker, text, interrupted: false, created_at: ago(18 - i * 0.3) }))
const detail = {
  interaction: { ...calls[0], transcript: null },
  turns,
  tool_invocations: [
    ['update_lead_qualification', 41], ['search_properties', 58], ['check_calendar_slots', 212], ['book_site_visit', 236],
  ].map(([tool_name, latency_ms], i) => ({ id: i + 1, tool_name, latency_ms, success: true, created_at: ago(17 - i) })),
  analytics: { outcome: 'booked', total_turns: 18, barge_in_count: 1 },
}

const routes = {
  '/health': { status: 'ok', dependencies: { postgres: 'connected', redis: 'connected' } },
  [`/admin/tenants/${TENANT}/branding`]: { agency_name: 'Sample Realty' },
  [`/admin/tenants/${TENANT}/stats`]: stats,
  [`/admin/tenants/${TENANT}/calls`]: { items: calls, total: calls.length },
  [`/admin/tenants/${TENANT}/calls/call-sample-1`]: detail,
}

const browser = await chromium.launch()
const page = await browser.newPage({ viewport: { width: 1440, height: 900 }, deviceScaleFactor: 1.5 })
await page.addInitScript((tenant) => {
  sessionStorage.setItem('propview_session_tenant', tenant)
  sessionStorage.setItem('propview_session_token', 'sample-token')
  sessionStorage.setItem('propview_session_user', JSON.stringify({ id: 1, email: 'owner@example.test', display_name: 'Owner', role: 'owner' }))
  sessionStorage.setItem('propview_session_expires', '2099-01-01T00:00:00Z')
}, TENANT)
await page.route('http://localhost:8001/**', (route) => {
  const req = route.request()
  const headers = { 'access-control-allow-origin': '*', 'access-control-allow-headers': '*' }
  if (req.method() === 'OPTIONS') return route.fulfill({ status: 204, headers })
  const path = new URL(req.url()).pathname
  return route.fulfill({ contentType: 'application/json', headers, body: JSON.stringify(routes[path] ?? {}) })
})

await page.goto(`${BASE}/`)
await page.getByRole('heading', { name: 'Dashboard' }).waitFor()
await page.waitForTimeout(1200)
await page.screenshot({ path: join(OUT, 'app-dashboard.png') })

await page.goto(`${BASE}/calls/call-sample-1`)
await page.getByText('Sample caller A').first().waitFor()
await page.waitForTimeout(800)
await page.screenshot({ path: join(OUT, 'app-call.png'), clip: { x: 0, y: 0, width: 1440, height: 900 } })
await browser.close()
console.log('captured')
