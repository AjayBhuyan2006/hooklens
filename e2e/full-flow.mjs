// End-to-end check of the whole product through a real browser:
//   register -> verify email -> log in -> create hook -> webhook arrives -> capture saved ->
//   worker forwards it -> DeliveryAttempt recorded -> view in React -> inspect headers/body ->
//   replay -> delivery history updates -> search and analytics work.
//
// It needs a RUNNING stack (see e2e/README.md): API, worker, dashboard, and a local test
// database. It starts its own tiny "destination" server, so no real service is contacted.
// It creates one throw-away user; run it only against a development/test database.
import http from 'node:http'
import { readFileSync } from 'node:fs'
import { chromium } from 'playwright'

const DASHBOARD = process.env.E2E_DASHBOARD_URL ?? 'http://localhost:5173'
const API = process.env.E2E_API_URL ?? 'http://localhost:8000'
const API_LOG = process.env.E2E_API_LOG // file where the API (EMAIL_BACKEND=console) prints the verification link
const RECEIVER_PORT = Number(process.env.E2E_RECEIVER_PORT ?? 9001)
const EMAIL = `e2e-${Date.now()}@example.com`
const PASSWORD = 'e2e long test password'

if (!API_LOG) {
  console.error('Set E2E_API_LOG to the file the API writes its log to (needed to read the email link).')
  process.exit(2)
}

let passed = 0
let failed = 0
function check(name, ok, detail = '') {
  ok ? passed++ : failed++
  console.log(`${ok ? 'PASS' : 'FAIL'} ${name}${detail ? '  ' + detail : ''}`)
}

// The destination of the relay: answers 200 and remembers what it got.
const received = []
const receiver = http.createServer((req, res) => {
  const chunks = []
  req.on('data', (c) => chunks.push(c))
  req.on('end', () => {
    received.push({ method: req.method, url: req.url, body: Buffer.concat(chunks).toString() })
    res.writeHead(200, { 'Content-Type': 'text/plain' }).end('received')
  })
})
await new Promise((resolve) => receiver.listen(RECEIVER_PORT, '127.0.0.1', resolve))

const browser = await chromium.launch()
try {
  const page = await (await browser.newContext({ viewport: { width: 1280, height: 900 } })).newPage()
  const pageErrors = []
  page.on('pageerror', (e) => pageErrors.push(String(e)))

  // 1-2. Register and confirm the email address
  await page.goto(`${DASHBOARD}/register`)
  await page.getByLabel('Email').fill(EMAIL)
  await page.getByLabel('Password', { exact: true }).fill(PASSWORD)
  await page.getByLabel('Repeat password').fill(PASSWORD)
  await page.getByRole('button', { name: 'Create account' }).click()
  await page.getByText(/check your email/i).first().waitFor()
  check('registration asks to confirm the email', true)

  let token = null
  for (let i = 0; i < 20 && !token; i++) {
    const found = [...readFileSync(API_LOG, 'utf8').matchAll(/verify-email\?token=([A-Za-z0-9_-]+)/g)]
    token = found.at(-1)?.[1] ?? null
    if (!token) await page.waitForTimeout(500)
  }
  check('verification link was emailed', Boolean(token))
  await page.goto(`${DASHBOARD}/verify-email?token=${token}`)
  await page.getByText(/confirmed|verified/i).first().waitFor()

  // 3. Log in
  await page.goto(`${DASHBOARD}/login`)
  await page.getByLabel('Email').fill(EMAIL)
  await page.getByLabel('Password').fill(PASSWORD)
  await page.getByRole('button', { name: 'Sign in' }).click()
  await page.waitForURL(`${DASHBOARD}/`)
  check('login reaches the dashboard', true)

  // 4. Create a hook that relays to the local destination (through the UI)
  await page.goto(`${DASHBOARD}/hooks`)
  await page.getByRole('button', { name: /New hook/ }).first().click()
  await page.getByLabel(/^Name/).fill('E2E hook')
  await page.getByLabel(/Relay URL/i).fill(`http://127.0.0.1:${RECEIVER_PORT}/in`)
  await page.getByRole('button', { name: 'Create hook' }).click()
  await page.getByText('E2E hook').first().waitFor()
  check('hook created in the UI', true)

  // Look up the webhook token through the signed-in browser session.
  const hook = await page.evaluate(async (api) => {
    const r = await fetch(`${api}/api/hooks`, { credentials: 'include' })
    const body = await r.json()
    return (Array.isArray(body) ? body : body.items).find((h) => h.name === 'E2E hook')
  }, API)

  // 5-6. A request reaches the public webhook URL and is captured
  const response = await fetch(`${API}/hook/${hook.token}?source=e2e`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', 'X-GitHub-Event': 'push' },
    body: JSON.stringify({ type: 'invoice.paid', amount: 42 }),
  })
  check('webhook endpoint accepts the request', response.status === 200 || response.status === 201 || response.status === 202, `status ${response.status}`)

  // 7-8. The worker forwards it and records the attempt
  for (let i = 0; i < 40 && received.length === 0; i++) await page.waitForTimeout(500)
  check('worker forwarded the request to the destination', received.length === 1 && received[0].body.includes('invoice.paid'))

  // 9-10. See it in the UI and inspect headers and body
  await page.goto(`${DASHBOARD}/requests`)
  await page.getByText('push', { exact: true }).first().waitFor() // event name comes from the X-GitHub-Event header
  check('capture appears in the request list', true)
  await page.locator('tbody tr').first().click()
  await page.waitForURL(/captures\/\d+/)
  await page.getByRole('tab', { name: /Headers/ }).click()
  check('headers tab shows the captured header', (await page.locator('main').innerText()).toLowerCase().includes('x-github-event'))
  await page.getByRole('tab', { name: 'Body' }).click()
  check('body tab shows the payload', (await page.locator('main').innerText()).includes('"amount"'))

  // 8 (UI side). Delivery tab shows the recorded attempt
  await page.getByRole('tab', { name: /Delivery/ }).click()
  await page.getByLabel('Attempt 1').first().waitFor()
  check('delivery tab shows attempt 1', true)

  // 11. Replay, and the delivery history grows
  await page.getByRole('button', { name: 'Replay', exact: true }).click()
  await page.getByRole('button', { name: 'Replay request' }).click()
  for (let i = 0; i < 40 && received.length < 2; i++) await page.waitForTimeout(500)
  check('replay reached the destination again', received.length === 2)
  await page.getByRole('tab', { name: /Delivery/ }).click()
  await page.waitForTimeout(1500)
  check('delivery history shows the replay job', (await page.getByLabel(/job \d+/i).count()) >= 2)

  // 12. Search and analytics
  await page.goto(`${DASHBOARD}/requests`)
  await page.getByLabel('Event name').fill('push')
  await page.getByRole('button', { name: 'Search' }).click()
  await page.waitForTimeout(800)
  check('search by event name finds the request', (await page.locator('tbody tr').count()) === 1)
  await page.goto(`${DASHBOARD}/`)
  await page.getByText('Requests in range').waitFor()
  check('analytics counts the request', /Requests in range\s*\n?\s*1/.test(await page.locator('main').innerText()))

  check('no uncaught errors in the browser', pageErrors.length === 0, pageErrors.join(' | '))
} catch (error) {
  failed++
  console.log(`FAIL unexpected error: ${error.message}`)
} finally {
  await browser.close()
  receiver.close()
}
console.log(`\n${passed} passed, ${failed} failed`)
process.exit(failed ? 1 : 0)
